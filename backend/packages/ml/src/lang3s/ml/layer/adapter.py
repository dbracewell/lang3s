"""Parameter-Efficient Fine-Tuning (PEFT) adapters for weight and activation spaces.

Implements Low-Rank Adaptation (LoRA) and Weight-Decomposed Low-Rank Adaptation (DoRA)
both as linear layer wrappers and as direct activation-space adapters for frozen encoder
representations (such as RoBERTa or XLM-R). Includes sequence-specialized adapters with
per-feature learned magnitudes and parallel LoRA+DoRA gated architectures.

The activation-space DoRA adapters treat their magnitude as a scale relative to the input's
own L2 norm, so a freshly initialized adapter passes its input through unchanged.
"""

import math
from typing import Optional

import torch
import torch.nn as nn
import torch.nn.functional as F


def _rescaled_direction(x: torch.Tensor, direction: torch.Tensor, eps: float) -> torch.Tensor:
    r"""Rescale each direction row to the L2 norm of the matching input row.

    Computes $\|h\|_2 \cdot \text{direction} / \max(\|\text{direction}\|_2, \epsilon)$ along the last
    dimension. The norms are computed in at least float32 so that half-precision inputs never
    divide by an `eps` whose reciprocal overflows. When `direction == x` the ratio is exactly 1
    for rows with $\|x\|_2 \ge \epsilon$ and $\|x\|_2 / \epsilon$ below that, so an all-zero row
    maps to zeros with finite gradients.

    Args:
        x: Input activation tensor of shape `(..., hidden_size)`.
        direction: Adapted direction tensor of the same shape as `x`.
        eps: Lower bound on the direction norm.

    Returns:
        Rescaled direction tensor with the shape and dtype of `direction`.
    """
    compute_dtype = torch.promote_types(direction.dtype, torch.float32)
    x_norm = torch.linalg.vector_norm(x.to(compute_dtype), dim=-1, keepdim=True)
    direction_wide = direction.to(compute_dtype)
    direction_norm = torch.linalg.vector_norm(direction_wide, dim=-1, keepdim=True).clamp_min(eps)
    return (direction_wide * (x_norm / direction_norm)).to(direction.dtype)


class LoRAActivationAdapter(nn.Module):
    r"""Low-Rank Adaptation (LoRA) applied directly in activation space.

    Applies a residual low-rank bottleneck transformation to hidden activation vectors
    without modifying the underlying frozen encoder weights:
        $$h' = h + \frac{\alpha}{r} W_B \text{Dropout}(W_A h)$$
    where $W_A \in \mathbb{R}^{r \times d}$ is down-projection initialized with Kaiming uniform,
    and $W_B \in \mathbb{R}^{d \times r}$ is up-projection initialized with zeros so the adapter
    acts as an identity mapping at initialization.

    Attributes:
        rank: Intrinsic rank dimension $r$ of the adapter bottleneck.
        alpha: LoRA scaling factor $\alpha$.
        scaling: Precomputed scaling coefficient $\alpha / r$.
    """

    def __init__(
        self,
        hidden_size: int,
        rank: int = 8,
        dropout: float = 0.1,
        alpha: int = 8,
    ) -> None:
        r"""Initialize the activation-space LoRA adapter.

        Args:
            hidden_size: Hidden representation dimensionality $d$.
            rank: Bottleneck dimension $r$ (typically 4, 8, 16).
            dropout: Dropout probability applied between down and up projections.
            alpha: Scaling multiplier $\alpha$.
        """
        super().__init__()
        self.rank = rank
        self.alpha = alpha
        self.scaling = self.alpha / self.rank

        # W_A (Down-projection: hidden_size -> rank)
        linear_down = nn.Linear(hidden_size, rank, bias=False)
        # W_B (Up-projection: rank -> hidden_size)
        linear_up = nn.Linear(rank, hidden_size, bias=False)

        self.adapter = nn.Sequential(
            linear_down,
            nn.Dropout(dropout),
            linear_up,
        )

        # Initialize down-projection with Kaiming uniform; up-projection with zeros
        nn.init.kaiming_uniform_(linear_down.weight, a=math.sqrt(5))
        nn.init.zeros_(linear_up.weight)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Apply the scaled low-rank residual update to the activation tensor.

        Args:
            x: Input activation tensor of shape `(..., hidden_size)`.

        Returns:
            Adapted activation tensor of identical shape `(..., hidden_size)`.
        """
        return x + self.scaling * self.adapter(x)


class DoRAActivationAdapter(nn.Module):
    r"""Weight-Decomposed Low-Rank Adaptation (DoRA) applied to activation vectors.

    Decomposes the adapted activation into a normalized direction vector and a
    learnable scalar magnitude relative to the input's own L2 norm:
        $$\Delta h = \frac{1}{r} W_{\text{up}} \text{Dropout}(W_{\text{down}} h)$$
        $$\text{direction} = h + \Delta h$$
        $$\hat{d} = \frac{\text{direction}}{\max(\|\text{direction}\|_2, \epsilon)}$$
        $$h' = m \cdot \|h\|_2 \cdot \hat{d}$$
    where $m \in \mathbb{R}$ is a learnable scalar magnitude initialized to 1.0. Because
    $W_{\text{up}}$ starts at zero, the adapter is an identity mapping at initialization.

    Attributes:
        rank: Bottleneck low-rank dimension.
        eps: Small epsilon constant for numerical stability during L2 normalization.
        magnitude: Learnable scalar scale relative to the input norm.
    """

    def __init__(
        self,
        hidden_size: int,
        rank: int = 8,
        dropout: float = 0.1,
        eps: float = 1e-6,
    ) -> None:
        """Initialize the DoRA activation adapter.

        Args:
            hidden_size: Dimensionality of input features.
            rank: Bottleneck rank $r$.
            dropout: Dropout probability applied in the low-rank path.
            eps: Numerical stability constant for Euclidean normalization.
        """
        super().__init__()

        self.rank = rank
        self.eps = eps

        # Low-rank adapter projections
        self.down = nn.Linear(hidden_size, rank, bias=False)
        self.up = nn.Linear(rank, hidden_size, bias=False)
        self.dropout = nn.Dropout(dropout)

        # Scaling factor
        self.scaling = 1.0 / rank

        # Learnable scalar magnitude parameter
        self.magnitude = nn.Parameter(torch.ones(1))

        # Initialize down projection with Kaiming uniform; up projection with zeros
        nn.init.kaiming_uniform_(self.down.weight, a=math.sqrt(5))
        nn.init.zeros_(self.up.weight)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Compute the direction-normalized and magnitude-scaled adapted activations.

        Args:
            x: Input tensor of shape `(..., hidden_size)`.

        Returns:
            Adapted tensor of shape `(..., hidden_size)`.
        """
        # Compute low-rank perturbation delta
        delta = self.up(self.dropout(self.down(x)))
        delta = self.scaling * delta

        # Update directional vector
        direction = x + delta

        # Normalize direction and rescale to the input norm, then apply the relative magnitude
        return self.magnitude * _rescaled_direction(x, direction, self.eps)


class DoRAActivationAdapterForSequence(nn.Module):
    r"""DoRA activation adapter tailored for sequence labeling (NER, chunking, POS).

    Operates on 3D token sequences `(batch, seq_len, hidden_size)`. Unlike standard DoRA
    which uses a single scalar magnitude, this layer learns a per-feature magnitude vector
    $m \in \mathbb{R}^d$, allowing independent rescaling across individual feature channels:
        $$\Delta h = \frac{1}{r} W_{\text{up}} \text{Dropout}(W_{\text{down}} h)$$
        $$\text{direction} = h + \Delta h$$
        $$\hat{d} = \frac{\text{direction}}{\max(\|\text{direction}\|_2, \epsilon)}$$
        $$h' = m \odot (\|h\|_2 \cdot \hat{d})$$
    The magnitude is relative to each token's input norm and starts at 1, so the adapter is an
    identity mapping at initialization.

    Attributes:
        magnitude: Learnable per-feature relative scale of shape `(hidden_size,)`.
    """

    def __init__(
        self,
        hidden_size: int,
        rank: int = 8,
        dropout: float = 0.1,
        eps: float = 1e-6,
    ) -> None:
        """Initialize the sequence DoRA adapter.

        Args:
            hidden_size: Hidden embedding dimension $d$.
            rank: Bottleneck low-rank dimension $r$.
            dropout: Dropout probability.
            eps: Epsilon constant for L2 norm stabilization.
        """
        super().__init__()

        self.rank = rank
        self.hidden_size = hidden_size
        self.eps = eps

        # Low-rank decomposition layers
        self.down = nn.Linear(hidden_size, rank, bias=False)
        self.up = nn.Linear(rank, hidden_size, bias=False)
        self.dropout = nn.Dropout(dropout)

        # Rank compensation scaling
        self.scaling = 1.0 / rank

        # Learnable per-feature magnitude vector of shape (hidden_size,)
        self.magnitude = nn.Parameter(torch.ones(hidden_size))

        # Initialization
        nn.init.kaiming_uniform_(self.down.weight, a=math.sqrt(5))
        nn.init.zeros_(self.up.weight)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Apply per-token directional normalization and per-channel magnitude scaling.

        Args:
            x: Sequence tensor of shape `(batch, seq_len, hidden_size)`.

        Returns:
            Adapted sequence tensor of shape `(batch, seq_len, hidden_size)`.
        """
        # Low-rank update
        delta = self.up(self.dropout(self.down(x)))
        delta = self.scaling * delta

        # Updated direction vector
        direction = x + delta

        # Normalize per token, rescale to the token's input norm, and apply per-feature magnitude
        return _rescaled_direction(x, direction, self.eps) * self.magnitude


class ParallelLoRAAndDoRAActivationAdapterForSequence(nn.Module):
    r"""Hybrid parallel LoRA and DoRA activation adapter with learned softmax gating.

    Simultaneously computes two distinct adaptation paths:
    1. A classic directional LoRA branch:
       $$\Delta h_{\text{LoRA}} = \frac{\alpha}{r} W_{\text{up}} \text{Dropout}(W_{\text{down}} h)$$
    2. A normalized DoRA branch with per-feature magnitude scaling:
       $$\Delta h_{\text{DoRA}} = (m \odot \|h\|_2 \cdot \text{normalize}(h + \Delta h_{\text{raw}})) - h$$
    3. Learned softmax gating combining both branches:
       $$[w_{\text{LoRA}}, w_{\text{DoRA}}] = \text{softmax}([g_{\text{LoRA}}, g_{\text{DoRA}}])$$
       $$h' = h + w_{\text{LoRA}} \Delta h_{\text{LoRA}} + w_{\text{DoRA}} \Delta h_{\text{DoRA}}$$

    Both residuals are zero at initialization, so the adapter starts as an identity mapping
    for any gate values. Provides superior stability on low-resource training sets while retaining capacity
    for larger corpora.
    """

    def __init__(
        self,
        hidden_size: int,
        rank_lora: int = 8,
        rank_dora: int = 8,
        alpha_lora: int = 8,
        dropout: float = 0.1,
        eps: float = 1e-6,
        init_dora_weight: float = 0.7,
        init_lora_weight: float = 0.3,
    ) -> None:
        """Initialize the parallel LoRA + DoRA adapter.

        Args:
            hidden_size: Hidden dimension of the encoder.
            rank_lora: Bottleneck rank for the LoRA branch.
            rank_dora: Bottleneck rank for the DoRA branch.
            alpha_lora: Scaling alpha for LoRA.
            dropout: Dropout probability.
            eps: Epsilon for DoRA directional normalization.
            init_dora_weight: Initial scalar gate logit for DoRA (defaults to 0.7).
            init_lora_weight: Initial scalar gate logit for LoRA (defaults to 0.3).
        """
        super().__init__()

        self.hidden_size = hidden_size
        self.rank_lora = rank_lora
        self.rank_dora = rank_dora
        self.eps = eps

        # ----- LoRA branch -----
        self.down_lora = nn.Linear(hidden_size, rank_lora, bias=False)
        self.up_lora = nn.Linear(rank_lora, hidden_size, bias=False)
        self.lora_scaling = alpha_lora / rank_lora

        # ----- DoRA branch -----
        self.down_dora = nn.Linear(hidden_size, rank_dora, bias=False)
        self.up_dora = nn.Linear(rank_dora, hidden_size, bias=False)
        self.dora_scaling = 1.0 / rank_dora

        # Per-feature magnitude vector
        self.magnitude = nn.Parameter(torch.ones(hidden_size))

        self.dropout = nn.Dropout(dropout)

        # ----- Gating between LoRA and DoRA -----
        self.gate_lora = nn.Parameter(torch.tensor(init_lora_weight, dtype=torch.float32))
        self.gate_dora = nn.Parameter(torch.tensor(init_dora_weight, dtype=torch.float32))

        # Weight initializations
        nn.init.kaiming_uniform_(self.down_lora.weight, a=math.sqrt(5))
        nn.init.zeros_(self.up_lora.weight)
        nn.init.kaiming_uniform_(self.down_dora.weight, a=math.sqrt(5))
        nn.init.zeros_(self.up_dora.weight)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Compute parallel LoRA and DoRA updates and combine via learned softmax gates.

        Args:
            x: Input tensor of shape `(batch, seq_len, hidden_size)`.

        Returns:
            Adapted output tensor of shape `(batch, seq_len, hidden_size)`.
        """
        # ----- 1. LoRA branch -----
        delta_lora = self.up_lora(self.dropout(self.down_lora(x)))
        delta_lora = self.lora_scaling * delta_lora

        # ----- 2. DoRA branch -----
        delta_dora_raw = self.up_dora(self.dropout(self.down_dora(x)))
        delta_dora_raw = self.dora_scaling * delta_dora_raw

        # Direction vector
        direction = x + delta_dora_raw

        # Scaled DoRA representation (relative to the input norm) and residual difference
        h_dora = _rescaled_direction(x, direction, self.eps) * self.magnitude
        delta_dora = h_dora - x

        # ----- 3. Gated combination -----
        gates = torch.stack([self.gate_lora, self.gate_dora], dim=0)
        weights = torch.softmax(gates, dim=0)
        w_lora, w_dora = weights[0], weights[1]

        # Combine residuals with input
        out = x + w_lora * delta_lora + w_dora * delta_dora
        return out


class LoRA(nn.Module):
    r"""Linear layer augmentation module implementing Low-Rank Adaptation (LoRA).

    Augments a pre-trained `nn.Linear` layer by freezing its weights and injecting
    trainable rank decomposition matrices:
        $$y = W_0 x + b_0 + \frac{\alpha}{r} B A x$$
    where $W_0 \in \mathbb{R}^{d_{\text{out}} \times d_{\text{in}}}$ is frozen,
    $A \in \mathbb{R}^{r \times d_{\text{in}}}$, and $B \in \mathbb{R}^{d_{\text{out}} \times r}$.
    """

    def __init__(
        self,
        original_layer: nn.Linear,
        rank: int = 8,
        alpha: int = 8,
        device: Optional[torch.device] = None,
    ) -> None:
        """Wrap and augment an existing `nn.Linear` layer with LoRA parameters.

        Args:
            original_layer: The pre-trained linear layer to adapt.
            rank: Low-rank bottleneck dimension $r$.
            alpha: Scaling multiplier $\alpha$.
            device: Optional torch device placement.
        """
        super().__init__()

        self.rank = rank
        self.scaling = alpha / rank
        self.in_features = original_layer.in_features
        self.out_features = original_layer.out_features
        self.has_bias = original_layer.bias is not None

        # Register frozen original weights as persistent buffers
        self.register_buffer(
            "original_weight",
            original_layer.weight.data.to(device) if device else original_layer.weight.data,
            persistent=True,
        )

        if self.has_bias:
            self.register_buffer(
                "original_bias",
                original_layer.bias.data.to(device) if device else original_layer.bias.data,
                persistent=True,
            )
        else:
            self.register_buffer("original_bias", None, persistent=True)

        # Trainable low-rank parameters: A (down) and B (up)
        target_device = device if device is not None else original_layer.weight.device
        target_dtype = original_layer.weight.dtype
        self.lora_A = nn.Parameter(torch.empty(rank, self.in_features, device=target_device, dtype=target_dtype))
        self.lora_B = nn.Parameter(torch.empty(self.out_features, rank, device=target_device, dtype=target_dtype))

        # Initialize A with Kaiming uniform; B with zeros for identity starting point
        nn.init.kaiming_uniform_(self.lora_A, a=math.sqrt(5))
        nn.init.zeros_(self.lora_B)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Perform linear transformation using frozen base weight plus scaled low-rank update.

        Args:
            x: Input tensor of shape `(..., in_features)`.

        Returns:
            Adapted output tensor of shape `(..., out_features)`.
        """
        original_output = F.linear(x, self.original_weight, self.original_bias)  # type:ignore

        lora_A_output = F.linear(x, self.lora_A)
        lora_B_output = F.linear(lora_A_output, self.lora_B)
        delta_output = lora_B_output * self.scaling
        return original_output + delta_output


class DoRA(nn.Module):
    r"""Weight-Decomposed Low-Rank Adaptation (DoRA) for linear layers.

    Decomposes the adapted weight matrix into magnitude $m$ and directional components:
        $$W_{\text{dir}} = W_0 + \frac{\alpha}{r} (B A)$$
        $$W_{\text{DoRA}} = m \odot \frac{W_{\text{dir}}}{\|W_{\text{dir}}\|_2}$$
        $$y = W_{\text{DoRA}} x + b$$
    where $m \in \mathbb{R}^{d_{\text{out}} \times 1}$ is initialized to the L2 norm of the
    original weight rows $\|W_0\|_2$.
    """

    def __init__(
        self,
        original_layer: nn.Linear,
        rank: int = 8,
        alpha: int = 8,
        eps: float = 1e-8,
    ) -> None:
        r"""Wrap and augment an existing `nn.Linear` layer with DoRA parameters.

        Args:
            original_layer: The pre-trained linear layer to adapt.
            rank: Bottleneck rank $r$.
            alpha: Scaling multiplier $\alpha$.
            eps: Small constant for numerical stability in row norm division.
        """
        super().__init__()
        target_device = original_layer.weight.device
        target_dtype = original_layer.weight.dtype
        self.register_buffer(
            "original_weight",
            original_layer.weight.data,
            persistent=True,
        )
        if original_layer.bias is not None:
            self.register_buffer(
                "original_bias",
                original_layer.bias.data,
                persistent=True,
            )
        else:
            self.register_buffer("original_bias", None, persistent=True)
        self.in_features = original_layer.in_features
        self.out_features = original_layer.out_features
        self.scaling = alpha / rank
        self.eps = eps

        # Low-rank factor matrices
        self.lora_A = nn.Parameter(torch.empty(rank, self.in_features, device=target_device, dtype=target_dtype))
        self.lora_B = nn.Parameter(torch.empty(self.out_features, rank, device=target_device, dtype=target_dtype))

        # Learnable magnitude initialized to row-wise L2 norm of the original weight matrix
        self.m = nn.Parameter(torch.linalg.norm(self.original_weight, dim=1, keepdim=True))

        nn.init.kaiming_uniform_(self.lora_A, a=math.sqrt(5))
        nn.init.zeros_(self.lora_B)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Compute the DoRA transformation with dynamically normalized directional weight.

        Args:
            x: Input tensor of shape `(..., in_features)`.

        Returns:
            Output tensor of shape `(..., out_features)`.
        """
        # 1. Compute low-rank weight perturbation Delta W
        delta_W = self.lora_B @ self.lora_A
        delta_W = delta_W * self.scaling

        # 2. Compute adapted directional weight matrix W_dir
        W_dir = self.original_weight + delta_W  # type: ignore

        # 3. Compute row-wise Euclidean norm of W_dir: [out_features, 1]
        W_dir_norm = torch.linalg.norm(W_dir, dim=1, keepdim=True) + self.eps

        # 4. Synthesize final DoRA weight with learned magnitude
        W_DoRA = self.m * (W_dir / W_dir_norm)

        # 5. Perform linear transformation
        return F.linear(x, W_DoRA, self.original_bias)  # type: ignore
