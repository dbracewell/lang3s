"""Hardware-portable local sliding-window attention mechanisms.

Provides `FastLocalWindowAttention` (implemented using `torch.roll`) and
`LocalWindowAttention` (implemented using clamped dynamic indexing). Both approaches
avoid `torch.nn.functional.unfold` and non-standard convolutions to guarantee seamless
execution and identical numerical behavior across Apple Silicon (MPS), CUDA, and CPU.
"""

import math

import torch
import torch.nn as nn
import torch.nn.functional as F


class FastLocalWindowAttention(nn.Module):
    """Fast sliding-window local self-attention using `torch.roll`.

    Limits attention to a local temporal neighborhood of radius $r$ ($w = 2r + 1$ tokens).
    Extracts sliding windows by circularly rolling tensor representations across offsets
    $[-r, r]$ along the sequence dimension, avoiding `unfold` or custom CUDA kernels so that
    it runs with native acceleration on Apple Silicon MPS, CUDA, and CPU.

    Boundary wrap-around artifacts caused by `torch.roll` are cleanly neutralized by masking
    out-of-bound window positions before softmax.

    Attributes:
        hidden: Total hidden representation dimensionality.
        heads: Number of attention heads.
        head_dim: Dimensionality per head (`hidden // heads`).
        r: Window radius (context extends $r$ tokens to the left and right).
        w: Total window width ($2r + 1$).
    """

    def __init__(
        self,
        hidden_size: int,
        num_heads: int = 2,
        window_radius: int = 3,
        dropout: float = 0.1,
    ) -> None:
        """Initialize the fast sliding-window local attention layer.

        Args:
            hidden_size: Total input and output feature dimension (must be divisible by num_heads).
            num_heads: Number of parallel attention heads.
            window_radius: Radius of the attention window ($r$).
            dropout: Attention weight dropout probability.

        Raises:
            AssertionError: If `hidden_size` is not evenly divisible by `num_heads`.
        """
        super().__init__()
        assert hidden_size % num_heads == 0, "hidden_size must be divisible by num_heads"

        self.hidden = hidden_size
        self.heads = num_heads
        self.head_dim = hidden_size // num_heads
        self.r = window_radius
        self.w = 2 * window_radius + 1

        self.q_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.k_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.v_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.out_proj = nn.Linear(hidden_size, hidden_size, bias=False)

        self.dropout = nn.Dropout(dropout)

    def extract_roll_windows(self, x: torch.Tensor) -> torch.Tensor:
        """Extract local neighborhood windows for each token using circular shifts (`torch.roll`).

        Args:
            x: Input tensor of shape `(batch, heads, seq_len, head_dim)`.

        Returns:
            Stacked window tensor of shape `(batch, heads, seq_len, window_size, head_dim)`.
        """
        windows = []
        for offset in range(-self.r, self.r + 1):
            # Roll along the sequence dimension (dim 2)
            rolled = torch.roll(x, shifts=offset, dims=2)
            windows.append(rolled)

        # Stack across window dimension: (batch, heads, seq_len, window_size, head_dim)
        return torch.stack(windows, dim=3)

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Compute local windowed multi-head attention.

        Args:
            x: Input sequence tensor of shape `(batch_size, seq_len, hidden_size)`.
            mask: Optional boolean attention mask of shape `(batch_size, seq_len)` where True
                indicates valid tokens and False indicates padding.

        Returns:
            Contextualized sequence tensor of shape `(batch_size, seq_len, hidden_size)`.
        """
        B, T, H = x.size()

        # Project to queries, keys, and values: (B, heads, T, head_dim)
        q = self.q_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)
        k = self.k_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)
        v = self.v_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)

        # Extract local windows via roll: (B, heads, T, W, head_dim)
        k_w = self.extract_roll_windows(k)
        v_w = self.extract_roll_windows(v)

        # Compute scaled dot-product attention logits: (B, heads, T, W)
        q_exp = q.unsqueeze(3)  # (B, heads, T, 1, head_dim)
        att = (q_exp * k_w).sum(-1) / math.sqrt(self.head_dim)

        # Explicit positional bounds to neutralize circular wrap-around from torch.roll
        pos = torch.arange(T, device=x.device).unsqueeze(1)  # (T, 1)
        offsets = torch.arange(-self.r, self.r + 1, device=x.device).unsqueeze(0)  # (1, W)
        orig_pos = pos - offsets  # (T, W)
        valid_mask = (orig_pos >= 0) & (orig_pos < T)  # (T, W)
        valid_mask = valid_mask.unsqueeze(0).unsqueeze(1)  # (1, 1, T, W)

        # Apply padding mask if provided
        if mask is not None:
            clamped_pos = orig_pos.clamp(0, T - 1)
            token_mask = mask[:, clamped_pos].unsqueeze(1).bool()  # (B, 1, T, W)
            valid_mask = valid_mask & token_mask

        # Mask out invalid locations with -inf
        att = att.masked_fill(~valid_mask, float("-inf"))

        # Neutralize rows where all tokens are masked out to avoid NaN gradients in softmax
        all_inf = torch.isneginf(att).all(-1, keepdim=True)
        att = att.masked_fill(all_inf, 0)

        # Compute attention probabilities
        att = torch.softmax(att, dim=-1)
        att = self.dropout(att)

        # Compute weighted sum across the window dimension: (B, heads, T, head_dim)
        out = (att.unsqueeze(-1) * v_w).sum(3)

        # Concatenate heads and project output: (B, T, hidden_size)
        out = out.transpose(1, 2).reshape(B, T, H)
        return self.out_proj(out)


class LocalWindowAttention(nn.Module):
    """Sliding-window local attention using dynamic tensor indexing and padding.

    Constructs window indices explicitly and gathers sliding windows from padded
    keys and values without using `unfold()`.
    """

    def __init__(
        self,
        hidden_size: int,
        num_heads: int = 2,
        window_radius: int = 3,
        dropout: float = 0.1,
    ) -> None:
        """Initialize the local window attention module.

        Args:
            hidden_size: Dimensionality of inputs and outputs.
            num_heads: Number of attention heads.
            window_radius: Local context radius ($r$).
            dropout: Attention dropout probability.
        """
        super().__init__()
        assert hidden_size % num_heads == 0, "hidden_size must be divisible by num_heads"

        self.hidden = hidden_size
        self.heads = num_heads
        self.head_dim = hidden_size // num_heads
        self.r = window_radius
        self.w = 2 * window_radius + 1

        self.q_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.k_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.v_proj = nn.Linear(hidden_size, hidden_size, bias=False)
        self.out_proj = nn.Linear(hidden_size, hidden_size, bias=False)

        self.dropout = nn.Dropout(dropout)

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Execute windowed attention using clamped index gathering.

        Args:
            x: Input sequence tensor of shape `(batch, seq_len, hidden_size)`.
            mask: Optional boolean sequence mask of shape `(batch, seq_len)`.

        Returns:
            Output sequence tensor of shape `(batch, seq_len, hidden_size)`.
        """
        B, T, H = x.size()

        # Multi-head projection: (B, heads, T, head_dim)
        q = self.q_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)
        k = self.k_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)
        v = self.v_proj(x).reshape(B, T, self.heads, self.head_dim).transpose(1, 2)

        # Pad sequence dimension of keys and values by window radius r on both sides
        k_pad = F.pad(k, (0, 0, self.r, self.r))
        v_pad = F.pad(v, (0, 0, self.r, self.r))

        # Dynamically build window gather indices: (T, w)
        idx = torch.arange(T, device=x.device).unsqueeze(1)
        offsets = torch.arange(-self.r, self.r + 1, device=x.device)
        window_indices = (idx + self.r) + offsets
        window_indices = window_indices.clamp(0, T + 2 * self.r - 1)

        # Gather local sliding windows: (B, heads, T, w, head_dim)
        k_win = k_pad[:, :, window_indices, :]
        v_win = v_pad[:, :, window_indices, :]

        # Compute dot product attention scores
        q_exp = q.unsqueeze(3)  # (B, heads, T, 1, head_dim)
        att = (q_exp * k_win).sum(-1) / math.sqrt(self.head_dim)  # (B, heads, T, w)

        # Apply padding and validity mask
        if mask is None:
            mask_pad = F.pad(torch.ones(1, 1, T, dtype=torch.bool, device=x.device), (self.r, self.r))
        else:
            mask_pad = F.pad(mask.unsqueeze(1).bool(), (self.r, self.r))
        mask_win = mask_pad[:, :, window_indices]  # (B, 1, T, w)
        att = att.masked_fill(~mask_win, float("-inf"))

        # Guard against entirely masked rows
        all_inf = torch.isneginf(att).all(-1, keepdim=True)
        att = att.masked_fill(all_inf, 0)

        # Softmax and dropout
        att = torch.softmax(att, dim=-1)
        att = self.dropout(att)

        # Aggregate values across window
        out = (att.unsqueeze(-1) * v_win).sum(dim=3)

        # Merge heads and project
        out = out.transpose(1, 2).reshape(B, T, H)
        return self.out_proj(out)
