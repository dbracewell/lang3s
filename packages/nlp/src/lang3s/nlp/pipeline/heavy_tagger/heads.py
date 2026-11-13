"""Neural prediction heads for the Heavy Tagger multitask transformer architecture.

Implements sentence-level classification (multiclass and multilabel) and
token-level sequence tagging heads, integrating optional LoRA/DoRA sequence
adapters, local window attention, Mixup data augmentation, and Focal Loss.
"""

from typing import Any, Optional

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.nn.modules.activation import MultiheadAttention

from lang3s.ml.augmentation.mixup import Mixup
from lang3s.ml.layer.adapter import (
    DoRAActivationAdapter,
    ParallelLoRAAndDoRAActivationAdapterForSequence,
)
from lang3s.ml.layer.attention import FastLocalWindowAttention
from lang3s.ml.layer.mlp import MLPClassificationHead
from lang3s.ml.loss.focal import FocalLoss

from .typedefs import TaskType


class SentenceClassificationHead(nn.Module):
    """Predict sentence labels, optionally using attention, adapters, or mixup.

    Supports multiclass classification (Softmax / CrossEntropy) and multilabel
    classification (Sigmoid / BCEWithLogits / Focal Loss).
    """

    def __init__(
        self,
        task_type: TaskType,
        hidden_size: int,
        num_labels: int,
        dora_rank: int = 8,
        lora_rank: int = 8,
        mixup_alpha: float = 0.2,
        use_mixup: bool = False,
        weights: Optional[torch.Tensor] = None,
        use_focal_loss: bool = False,
        num_attention_heads: int = 0,
        use_adapter: bool = False,
        dropout: float = 0.15,
        **kwargs: Any,
    ) -> None:
        """Initialize sentence prediction head with optional adapters and attention.

        Args:
            task_type: Either SENTENCE (multiclass) or SENTENCE_MULTILABEL.
            hidden_size: Input feature dimension from the trunk encoder.
            num_labels: Number of output classification targets.
            dora_rank: Low-rank dimension for DoRA adapters.
            lora_rank: Low-rank dimension for LoRA adapters.
            mixup_alpha: Beta distribution parameter for Mixup augmentation.
            use_mixup: Whether to activate Mixup training augmentation.
            weights: Optional per-class loss weights tensor.
            use_focal_loss: Whether to use FocalLoss instead of BCE/CrossEntropy.
            num_attention_heads: Number of MultiheadAttention heads (0 to disable).
            use_adapter: Whether to wrap inputs with LoRA/DoRA adapters.
            dropout: Dropout probability before classification projection.
            **kwargs: Extra ignored arguments passed from configuration.
        """
        super(SentenceClassificationHead, self).__init__()
        self.task_type = task_type
        self.num_attention_heads: int = num_attention_heads
        self.use_adapter = use_adapter
        self.mixup_alpha = mixup_alpha
        self.mixup = None
        self.attention_layer = None
        self.dora_adapter = None
        self.dropout = nn.Dropout(dropout)

        if self.use_adapter:
            if self.num_attention_heads > 0:
                self.dora_adapter = ParallelLoRAAndDoRAActivationAdapterForSequence(
                    hidden_size=hidden_size, rank_dora=dora_rank, rank_lora=lora_rank
                )
            else:
                self.dora_adapter = DoRAActivationAdapter(hidden_size=hidden_size, rank=dora_rank)

        if self.num_attention_heads > 0:
            self.attention_layer = MultiheadAttention(hidden_size, num_heads=num_attention_heads, batch_first=True)

        loss_type = "multiclass" if self.task_type == TaskType.SENTENCE else "multilabel"
        if use_focal_loss:
            self.loss_function = FocalLoss(
                alpha=weights,
                loss_type=loss_type,
                reduction="mean",
            )
        elif self.task_type == TaskType.SENTENCE:
            self.loss_function = nn.CrossEntropyLoss(weight=weights)
        else:
            self.loss_function = nn.BCEWithLogitsLoss(pos_weight=weights)

        if use_mixup:
            self.mixup = Mixup(alpha=self.mixup_alpha, loss_fn=self.loss_function)

        self.classifier = MLPClassificationHead(
            hidden=hidden_size,
            num_labels=num_labels,
        )

    def forward(
        self,
        hidden: torch.Tensor,
        mask: Optional[torch.Tensor] = None,
        labels: Optional[torch.Tensor] = None,
        return_logits: bool = False,
    ) -> Any:
        """Compute predictions or logits and, when labels are supplied, a loss.

        Args:
            hidden: Input embedding tensor (shape: `[B, H]` or `[B, T, H]`).
            mask: Optional boolean sequence mask (shape: `[B, T]`).
            labels: Ground truth target labels for training loss computation.
            return_logits: If True, return raw unbounded logits instead of argmax/sigmoid.

        Returns:
            If labels are supplied: `(logits, loss)`.
            If return_logits: `logits`.
            Otherwise: predicted class IDs (multiclass) or binary indicator tensor (multilabel).
        """
        x = hidden

        if self.dora_adapter is not None:
            x = self.dora_adapter(x)

        if self.attention_layer is not None and x.dim() == 3:
            key_padding_mask = None
            if mask is not None:
                key_padding_mask = ~mask.bool()

            attn_out, _ = self.attention_layer(
                x,
                x,
                x,
                key_padding_mask=key_padding_mask,
                need_weights=False,
            )
            pooled = attn_out.mean(dim=1)
        else:
            if x.dim() == 3:
                pooled = x.mean(dim=1)
            else:
                pooled = x

        pooled = self.dropout(pooled)

        if labels is not None:
            if self.mixup is not None:
                pooled, y_a, y_b, lam = self.mixup.augment(pooled, labels)
                logits = self.classifier(pooled)
                loss = self.mixup(logits, y_a, y_b, lam)
                return logits, loss

            logits = self.classifier(pooled)
            loss = self.loss_function(logits, labels)
            return logits, loss
        else:
            logits = self.classifier(pooled)
            if return_logits:
                return logits

            if self.task_type == TaskType.SENTENCE_MULTILABEL:
                probs = torch.sigmoid(logits)
                return (probs > 0.5).int()
            else:
                return torch.argmax(logits, dim=-1)


class TokenClassificationHead(nn.Module):
    """Predict token labels with optional local window attention and adapters.

    Designed for BIO sequence tagging across sentence token sequences, supporting
    fast local window attention and low-rank LoRA/DoRA sequence adaptation.
    """

    def __init__(
        self,
        hidden_size: int,
        num_labels: int,
        dora_rank: int = 8,
        lora_rank: int = 8,
        num_attention_heads: int = 0,
        use_adapter: bool = False,
        dropout: float = 0.15,
        window_radius: int = 2,
        weights: Optional[torch.Tensor] = None,
        **kwargs: Any,
    ) -> None:
        """Initialize token classification head.

        Args:
            hidden_size: Embedding feature dimension.
            num_labels: Number of output token classes (including 'O' and BIO tags).
            dora_rank: Rank for DoRA adapter.
            lora_rank: Rank for LoRA adapter.
            num_attention_heads: Number of attention heads for local window attention.
            use_adapter: Whether to apply sequence adapter layers.
            dropout: Dropout probability.
            window_radius: Radius for FastLocalWindowAttention receptive field.
            weights: Optional per-class cross-entropy weights tensor.
            **kwargs: Extra ignored arguments passed from configuration.
        """
        super(TokenClassificationHead, self).__init__()
        self.task_type = TaskType.TOKEN
        self.num_labels = num_labels
        self.attention_layer = None
        self.weights = weights
        self.dropout = nn.Dropout(dropout)

        if use_adapter:
            self.dora_adapter = ParallelLoRAAndDoRAActivationAdapterForSequence(
                hidden_size=hidden_size, rank_lora=lora_rank, rank_dora=dora_rank
            )
        else:
            self.dora_adapter = nn.Identity()

        if num_attention_heads > 0:
            self.attention_layer = FastLocalWindowAttention(
                hidden_size=hidden_size,
                window_radius=window_radius,
                num_heads=num_attention_heads,
                dropout=dropout,
            )

        self.classifier = MLPClassificationHead(num_labels=num_labels, hidden=hidden_size)

    def forward(
        self,
        hidden: torch.Tensor,
        mask: Optional[torch.Tensor],
        labels: Optional[torch.Tensor] = None,
        return_logits: bool = False,
    ) -> Any:
        """Compute token-level predictions or logits and, when labels are supplied, a loss.

        Args:
            hidden: Sequence tensor (shape: `[B, T, H]`).
            mask: Boolean mask indicating valid token positions (shape: `[B, T]`).
            labels: Ground truth token label IDs (shape: `[B, T]`).
            return_logits: Whether to return raw logits tensor instead of decoded paths.

        Returns:
            If labels are supplied: `(logits, loss)` or `(best_paths, loss)`.
            If return_logits: `logits`.
            Otherwise: List of predicted integer label paths per batch element.

        Raises:
            ValueError: If mask is None.
        """
        if mask is None:
            raise ValueError("Mask is required for token classification")

        x = self.dora_adapter(hidden)  # (B, T, H)

        if self.attention_layer is not None:
            attn_out = self.attention_layer(x, mask=mask)
        else:
            attn_out = x

        attn_out = self.dropout(attn_out)
        logits = self.classifier(attn_out)  # (B, T, C)

        pred_ids = logits.argmax(dim=-1)  # (B, T)
        best_paths = [p[m.bool()].tolist() for p, m in zip(pred_ids, mask)]

        if labels is not None:
            loss = F.cross_entropy(
                logits.view(-1, self.num_labels),  # (B*T, C)
                labels.view(-1),  # (B*T)
                ignore_index=-100,
                weight=self.weights,
            )
            if return_logits:
                return logits, loss

            return best_paths, loss

        if return_logits:
            return logits

        return best_paths
