"""Mixup data augmentation module for representation learning and classification.

Implements the Mixup regularization technique (Zhang et al.), which trains neural
networks on convex combinations of pairs of examples and their corresponding labels.
"""

from typing import Tuple

import torch
import torch.distributions as dist
from torch import nn


class Mixup(nn.Module):
    """Mixup data augmentation module and blended loss evaluator.

    During training, linearly interpolates pairs of feature vectors:
        $$\tilde{x} = \lambda x_i + (1 - \lambda) x_j$$
    where $\lambda \sim \text{Beta}(\alpha, \alpha)$. Computes the composite loss:
        $$\mathcal{L} = \lambda \mathcal{L}(f(\tilde{x}), y_i) + (1 - \lambda) \mathcal{L}(f(\tilde{x}), y_j)$$

    Attributes:
        alpha: Hyperparameter governing the Beta distribution shape. If $\alpha \le 0$,
            Mixup is disabled ($\lambda = 1.0$).
        loss_fn: Underlying loss criterion (defaults to `nn.CrossEntropyLoss()`).
    """

    def __init__(
        self,
        alpha: float = 0.2,
        loss_fn: nn.Module | None = None,
    ) -> None:
        """Initialize the Mixup augmentation module.

        Args:
            alpha: Shape parameter for Beta distribution ($\alpha > 0$).
            loss_fn: Loss function to evaluate predictions against targets.
        """
        super().__init__()
        self.alpha = alpha
        self.loss_fn = loss_fn if loss_fn is not None else nn.CrossEntropyLoss()
        if self.alpha > 0.0:
            self.beta_dist = dist.Beta(self.alpha, self.alpha)

    def augment(
        self,
        x: torch.Tensor,
        y: torch.Tensor,
    ) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """Perform Mixup blending on a batch of inputs and targets.

        Permutes the batch randomly and computes the convex combination of original
        and permuted samples using a coefficient drawn from the Beta distribution.

        Args:
            x: Input feature tensor of shape `(batch_size, ...)`.
            y: Target label tensor of shape `(batch_size, ...)`.

        Returns:
            Tuple of `(mixed_x, y_a, y_b, lam)`:
            - `mixed_x`: Convex combination of input features.
            - `y_a`: Original targets $y_i$.
            - `y_b`: Permuted targets $y_j$.
            - `lam`: Scalar mixing coefficient $\lambda \in [0, 1]$.
        """
        # Sample mixing coefficient lambda
        if self.alpha > 0:
            lam = self.beta_dist.sample().to(device=x.device, dtype=x.dtype)
        else:
            lam = torch.tensor(1.0, device=x.device, dtype=x.dtype)

        batch_size = x.size(0)
        # Randomly permute batch indices
        index = torch.randperm(batch_size, device=x.device)

        # Blend input features: lam * x + (1 - lam) * x[index]
        mixed_x: torch.Tensor = lam * x + (1 - lam) * x[index, ...]
        y_a, y_b = y, y[index]
        return mixed_x, y_a, y_b, lam

    def forward(
        self,
        pred: torch.Tensor,
        y_a: torch.Tensor,
        y_b: torch.Tensor,
        lam: torch.Tensor | float,
    ) -> torch.Tensor:
        """Evaluate the interpolated loss combining predictions against targets $y_a$ and $y_b$.

        Formula:
            $$\mathcal{L} = \lambda \mathcal{L}_{\text{orig}} + (1 - \lambda) \mathcal{L}_{\text{perm}}$$
            where $\mathcal{L}_{\text{orig}} = \text{loss\_fn}(\text{pred}, y_a)$ and
            $\mathcal{L}_{\text{perm}} = \text{loss\_fn}(\text{pred}, y_b)$.

        Args:
            pred: Model prediction logits.
            y_a: Original target labels.
            y_b: Permuted target labels.
            lam: Mixing coefficient weight applied to $y_a$.

        Returns:
            Computed scalar loss tensor.
        """
        return lam * self.loss_fn(pred, y_a) + (1 - lam) * self.loss_fn(pred, y_b)
