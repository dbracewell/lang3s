"""Multilayer perceptron classification heads.

Provides `MLPClassificationHead` for mapping contextualized token representations
or sentence embeddings into class prediction logits using LayerNorm, GELU activations,
dropout, and Kaiming uniform weight initialization.
"""

import torch
from torch import nn
from torch.nn import init


class MLPClassificationHead(nn.Module):
    """Multilayer Perceptron (MLP) classification head for token or sequence classification.

    Architecture:
        1. `LayerNorm(hidden)` -> `Dropout(dropout)`
        2. `Linear(hidden, hidden)` -> `GELU()` -> `Dropout(dropout)`
        3. `Linear(hidden, hidden // 2)` -> `GELU()` -> `Dropout(dropout)`
        4. `Linear(hidden // 2, num_labels)`

    Linear layers are initialized with Kaiming uniform initialization and zero biases.
    """

    def __init__(
        self,
        hidden: int,
        num_labels: int,
        dropout: float = 0.3,
    ) -> None:
        """Initialize the classification head.

        Args:
            hidden: Input embedding dimensionality from the encoder.
            num_labels: Number of target output classes/labels.
            dropout: Dropout probability applied throughout the network.
        """
        super().__init__()
        self.net = nn.Sequential(
            nn.LayerNorm(hidden),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden // 2, num_labels),
        )
        self.__init_weights()

    def __init_weights(self) -> None:
        """Initialize linear layer weights using Kaiming uniform distribution and zero biases."""
        for m in self.net.modules():
            if isinstance(m, nn.Linear):
                init.kaiming_uniform_(m.weight, nonlinearity="relu")
                if m.bias is not None:
                    init.constant_(m.bias, 0)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Forward pass computing classification logits from input representations.

        Args:
            x: Input feature tensor of shape `(..., hidden)`.

        Returns:
            Output logits tensor of shape `(..., num_labels)`.
        """
        return self.net(x)
