"""Focal Loss implementations for class-imbalanced multi-class, binary, and multi-label tasks.

Implements Focal Loss (Lin et al.) to dynamically down-weight the loss assigned to
easy examples and focus learning on hard, misclassified instances:
    $$\text{FL}(p_t) = -\alpha_t (1 - p_t)^\gamma \log(p_t)$$
Includes `MaskedFocalLoss` with support for PyTorch `ignore_index` masking
(e.g., ignoring subword continuation tokens or padding indices).
"""

import torch
import torch.nn as nn
import torch.nn.functional as F


class FocalLoss(nn.Module):
    """Focal Loss supporting multi-class, binary, and multi-label classification.

    Applies a modulating factor $(1 - p_t)^\gamma$ to cross-entropy loss, suppressing
    gradients from well-classified examples while concentrating learning on ambiguous
    or hard examples.

    Attributes:
        gamma: Focusing parameter $\gamma \ge 0$. When $\gamma = 0$, Focal Loss reduces
            to standard Cross Entropy.
        alpha: Weighting factor $\alpha$ for class balancing. In multi-class mode a scalar
            alpha applies the same weight to every class, and a 1-D tensor alpha must have one
            entry per class. In binary or multilabel mode a scalar alpha weights positives.
        loss_type: Problem type ('multiclass', 'binary', or 'multilabel').
        reduction: Reduction method ('mean', 'sum', or 'none').
    """

    def __init__(
        self,
        gamma: float = 2.0,
        alpha: float | torch.Tensor | None = 0.25,
        loss_type: str = "multiclass",
        reduction: str = "mean",
    ) -> None:
        """Initialize the Focal Loss criterion.

        Args:
            gamma: Focusing exponent $\gamma$. Higher values decrease loss contribution
                from easy examples.
            alpha: Weighting factor. In multi-class mode a scalar applies the same weight to
                every class, and a 1-D tensor must have one entry per class. In binary or
                multilabel mode a scalar weights positives as `alpha` and negatives as `1 - alpha`.
            loss_type: Loss formulation: 'multiclass', 'binary', or 'multilabel'.
            reduction: Reduction mode applied to output: 'mean', 'sum', or 'none'.

        Raises:
            ValueError: If `loss_type` is not 'multiclass', 'binary', or 'multilabel'.
        """
        super().__init__()
        self.gamma = gamma
        self.reduction = reduction
        self.loss_type = loss_type.lower()

        if self.loss_type not in ["multiclass", "binary", "multilabel"]:
            raise ValueError("loss_type must be 'multiclass', 'binary', or 'multilabel'")

        self.alpha: torch.Tensor | None
        self._alpha_is_scalar = isinstance(alpha, (int, float)) or (
            isinstance(alpha, torch.Tensor) and alpha.dim() == 0
        )
        if isinstance(alpha, (int, float)):
            self.alpha = torch.tensor([alpha], dtype=torch.float32)
        elif isinstance(alpha, torch.Tensor):
            self.alpha = alpha.float()
        else:
            self.alpha = None

    def forward(self, logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        """Compute the focal loss between unnormalized logits and ground-truth targets.

        Args:
            logits: Predicted raw logits of shape `(N, C)` or `(N, ...)`.
            targets: Target labels. For 'multiclass', integer class indices `(N,)`;
                for 'binary' or 'multilabel', binary flags matching logits shape.

        Returns:
            Computed loss tensor (scalar if reduction is 'mean' or 'sum').
        """
        if self.loss_type == "multiclass":
            num_classes = logits.size(-1)
            logits_flat = logits.reshape(-1, num_classes) if logits.ndim > 2 else logits
            targets_flat = targets.reshape(-1) if targets.ndim > 1 else targets
            ce_loss = F.cross_entropy(logits_flat, targets_flat, reduction="none").view_as(targets)
            pt = torch.exp(-ce_loss)
            if self.alpha is not None and self._alpha_is_scalar:
                alpha_t = self.alpha.reshape(()).to(device=pt.device, dtype=pt.dtype)
            elif self.alpha is not None:
                alpha_device = self.alpha.to(logits.device).view(-1)
                if alpha_device.numel() != num_classes:
                    raise ValueError(
                        f"Expected alpha to have {num_classes} elements for multiclass loss, "
                        f"but got {alpha_device.numel()}."
                    )
                alpha_t = alpha_device.gather(0, targets.reshape(-1)).view_as(targets)
            else:
                alpha_t = torch.ones_like(pt)

        elif self.loss_type in ["binary", "multilabel"]:
            ce_loss = F.binary_cross_entropy_with_logits(logits, targets.float(), reduction="none")
            p = torch.sigmoid(logits)
            pt = p * targets + (1 - p) * (1 - targets)
            if self.alpha is not None:
                alpha_device = self.alpha.to(logits.device)
                if (
                    self.loss_type == "multilabel"
                    and alpha_device.dim() == 1
                    and alpha_device.size(0) == logits.size(-1)
                ):
                    alpha_view = alpha_device.view(*([1] * (targets.dim() - 1)), -1).expand_as(targets)
                    alpha_t = alpha_view * targets + (1 - alpha_view) * (1 - targets)
                else:
                    alpha_t = alpha_device * targets + (1 - alpha_device) * (1 - targets)
            else:
                alpha_t = torch.ones_like(pt)

        else:
            raise NotImplementedError

        # Modulating factor: (1 - p_t)^gamma
        modulating_factor = (1.0 - pt) ** self.gamma

        # Weighted loss
        loss = alpha_t * modulating_factor * ce_loss

        if self.reduction == "mean":
            return loss.mean()
        elif self.reduction == "sum":
            return loss.sum()
        else:
            return loss


class MaskedFocalLoss(nn.Module):
    """Focal Loss with explicit `ignore_index` support for masked token classification.

    Filters out tokens matching `ignore_index` (such as padding tokens or subword
    continuations with label `-100`) before computing focal modulating factors and reduction.

    In multi-class mode a scalar `alpha` applies the same weight to every class, and a
    1-D tensor `alpha` must have one entry per class. In binary or multilabel mode a scalar
    `alpha` weights positives.
    """

    def __init__(
        self,
        gamma: float = 2.0,
        alpha: float | torch.Tensor | None = 0.25,
        loss_type: str = "multiclass",
        reduction: str = "mean",
        ignore_index: int = -100,
    ) -> None:
        """Initialize the masked focal loss criterion.

        Args:
            gamma: Focusing parameter $\gamma$.
            alpha: Weighting factor or class weights tensor. In multi-class mode a scalar
                applies the same weight to every class, and a 1-D tensor must have one entry
                per class. In binary or multilabel mode a scalar weights positives.
            loss_type: Loss formulation: 'multiclass', 'binary', or 'multilabel'.
            reduction: Reduction mode: 'mean', 'sum', or 'none'.
            ignore_index: Target value to mask out from loss computation (defaults to -100).

        Raises:
            ValueError: If `loss_type` is not supported.
        """
        super().__init__()
        self.gamma = gamma
        self.reduction = reduction
        self.loss_type = loss_type.lower()
        self.ignore_index = ignore_index

        if self.loss_type not in ["multiclass", "binary", "multilabel"]:
            raise ValueError("loss_type must be 'multiclass', 'binary', or 'multilabel'")

        self.alpha: torch.Tensor | None
        self._alpha_is_scalar = isinstance(alpha, (int, float)) or (
            isinstance(alpha, torch.Tensor) and alpha.dim() == 0
        )
        if isinstance(alpha, (int, float)):
            self.alpha = None if alpha is None else torch.tensor([alpha], dtype=torch.float32)
        else:
            self.alpha = alpha.float() if isinstance(alpha, torch.Tensor) else None

    def forward(self, logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        """Filter out ignored indices and evaluate the focal loss.

        Args:
            logits: Prediction logits of shape `(N, C)` or `(batch, seq_len, C)`.
            targets: Target labels matching spatial shape.

        Returns:
            Evaluated loss tensor.
        """
        # 0. Mask ignored indices before focal loss computation
        keep_mask: torch.Tensor | None = None
        if self.ignore_index is not None and self.loss_type == "multiclass":
            keep = (targets != self.ignore_index).view(-1)
            if keep.sum() == 0:
                return logits.sum() * 0.0
            logits = logits.reshape(-1, logits.size(-1))[keep]
            targets = targets.reshape(-1)[keep]

        elif self.ignore_index is not None and self.loss_type in ["binary", "multilabel"]:
            keep_mask = targets != self.ignore_index
            if keep_mask.sum() == 0:
                return logits.sum() * 0.0
            targets = torch.where(keep_mask, targets, torch.zeros_like(targets))

        # 1. Multi-class Cross-Entropy and probability p_t
        if self.loss_type == "multiclass":
            ce_loss = F.cross_entropy(logits, targets, reduction="none")
            pt = torch.exp(-ce_loss)

            if self.alpha is not None and self._alpha_is_scalar:
                alpha_t = self.alpha.reshape(()).to(device=pt.device, dtype=pt.dtype)
            elif self.alpha is not None:
                alpha_device = self.alpha.to(logits.device).view(-1)
                num_classes = logits.size(-1)
                if alpha_device.numel() != num_classes:
                    raise ValueError(
                        f"Expected alpha to have {num_classes} elements for multiclass loss, "
                        f"but got {alpha_device.numel()}."
                    )
                alpha_t = alpha_device.gather(0, targets.view(-1)).view_as(targets)
            else:
                alpha_t = torch.ones_like(pt)

        # 2. Binary / Multi-label BCE and probability p_t
        elif self.loss_type in ["binary", "multilabel"]:
            ce_loss = F.binary_cross_entropy_with_logits(logits, targets.float(), reduction="none")

            p = torch.sigmoid(logits)
            pt = p * targets + (1 - p) * (1 - targets)

            if self.alpha is not None:
                alpha = self.alpha.to(logits.device)
                if self.loss_type == "multilabel" and alpha.dim() == 1 and alpha.size(0) == logits.size(-1):
                    alpha_t = alpha.view(*([1] * (targets.dim() - 1)), -1).expand_as(targets)
                    alpha_t = alpha_t * targets + (1 - alpha_t) * (1 - targets)
                else:
                    alpha_t = alpha * targets + (1 - alpha) * (1 - targets)
            else:
                alpha_t = torch.ones_like(pt)

        else:
            raise NotImplementedError

        # 3. Apply Focal Loss formula
        modulating_factor = (1.0 - pt) ** self.gamma
        loss = alpha_t * modulating_factor * ce_loss

        if keep_mask is not None:
            loss = loss * keep_mask.to(loss.dtype)

        # 4. Reduction
        if self.reduction == "mean":
            if keep_mask is not None:
                return loss.sum() / keep_mask.sum().clamp(min=1)
            return loss.mean()
        elif self.reduction == "sum":
            return loss.sum()
        else:
            return loss
