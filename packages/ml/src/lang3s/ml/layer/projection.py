"""Semantic vector space projection heads.

Provides `SemanticProjectionHead` for mapping transformer hidden states
into an L2-normalized vector space suitable for semantic search and retrieval.
"""

import torch
import torch.nn as nn
import torch.nn.functional as F


class SemanticProjectionHead(nn.Module):
    """Feedforward projection head mapping encoder hidden states to a normalized semantic space.

    Architecture:
        1. `Linear(input_dim, hidden_dim)`
        2. `GELU()` activation
        3. `Dropout(0.1)`
        4. `Linear(hidden_dim, output_dim)`
        5. `F.normalize(p=2, dim=-1)` (L2 unit vector projection)
    """

    def __init__(
        self,
        input_dim: int,
        output_dim: int = 768,
        hidden_dim: int = 1024,
    ) -> None:
        """Initialize the semantic projection head.

        Args:
            input_dim: Input representation dimensionality (e.g. 768 or 1024).
            output_dim: Target semantic vector space dimension (defaults to 768).
            hidden_dim: Intermediate projection layer dimension (defaults to 1024).
        """
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(input_dim, hidden_dim),
            nn.GELU(),
            nn.Dropout(0.1),
            nn.Linear(hidden_dim, output_dim),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Project input embeddings and normalize to unit Euclidean length along the last dimension.

        Args:
            x: Input tensor of shape `(..., input_dim)`.

        Returns:
            L2-normalized semantic vector tensor of shape `(..., output_dim)`.
        """
        x = self.net(x)
        return F.normalize(x, p=2, dim=-1)
