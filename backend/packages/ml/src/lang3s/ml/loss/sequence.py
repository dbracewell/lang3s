"""Sequence labeling transition constraint objectives and losses.

Provides `TransitionPenaltyLoss` for enforcing valid BIO (Begin, Inside, Outside)
tag transition sequences in Named Entity Recognition (NER) and sequence chunking models
without requiring a full Linear-Chain CRF.
"""

from typing import Mapping

import torch
import torch.nn as nn


class TransitionPenaltyLoss(nn.Module):
    """Vectorized transition penalty loss for BIO sequence tagging.

    Softly penalizes structurally invalid transitions during training:
    1. $O \to I\text{-}X$ (cannot transition directly from outside an entity into an inside tag).
    2. $B\text{-}Y \to I\text{-}X$ where $X \ne Y$ (cannot transition into an inside tag of a different entity type).
    3. $I\text{-}Y \to I\text{-}X$ where $X \ne Y$
       (cannot switch entity types inside a span without a new $B\text{-}$ tag).

    Fully vectorized using tensor lookup buffers for prefix and type codes, executing in
    constant time without Python iteration.

    Attributes:
        penalty: Multiplier weight applied to the fraction of illegal transitions.
        prefix_ids: Buffer mapping class indices to prefix codes (0 for O, 1 for B, 2 for I).
        type_ids: Buffer mapping class indices to entity type hash buckets.
    """

    def __init__(
        self,
        idx2label: Mapping[int, str],
        penalty: float = 0.1,
    ) -> None:
        """Initialize the transition penalty loss from a label dictionary.

        Args:
            idx2label: Mapping from integer label indices to BIO string tags (e.g., "O", "B-PER", "I-PER").
            penalty: Loss scaling coefficient (defaults to 0.1).
        """
        super().__init__()
        self.penalty = penalty

        # Precompute prefix and type IDs for fast GPU vectorization
        num_classes = len(idx2label)
        prefixes = [0] * num_classes
        types = [-1] * num_classes
        type_to_id: dict[str, int] = {}

        for idx, lbl in idx2label.items():
            if lbl == "O" or "-" not in lbl:
                prefixes[idx] = 0  # O = 0 (or non-BIO label)
                types[idx] = -1  # No entity type
            else:
                p, t = lbl.split("-", 1)
                prefixes[idx] = 1 if p == "B" else (2 if p == "I" else 0)
                if prefixes[idx] == 0:
                    types[idx] = -1
                else:
                    if t not in type_to_id:
                        type_to_id[t] = len(type_to_id)
                    types[idx] = type_to_id[t]

        prefix_tensor = torch.tensor(prefixes, dtype=torch.long)
        type_tensor = torch.tensor(types, dtype=torch.long)

        # Precompute (C, C) illegal transition matrix M[prev, curr] in {0.0, 1.0}
        prev_prefix = prefix_tensor.unsqueeze(1)  # (C, 1)
        curr_prefix = prefix_tensor.unsqueeze(0)  # (1, C)
        prev_type = type_tensor.unsqueeze(1)  # (C, 1)
        curr_type = type_tensor.unsqueeze(0)  # (1, C)

        curr_is_I = curr_prefix == 2
        prev_is_O = prev_prefix == 0
        illegal_O_to_I = curr_is_I & prev_is_O

        prev_is_B_or_I = (prev_prefix == 1) | (prev_prefix == 2)
        illegal_type = curr_is_I & prev_is_B_or_I & (prev_type != curr_type)

        illegal_matrix = (illegal_O_to_I | illegal_type).float()

        self.register_buffer("prefix_ids", prefix_tensor)
        self.register_buffer("type_ids", type_tensor)
        self.register_buffer("illegal_matrix", illegal_matrix)

    def forward(
        self,
        logits: torch.Tensor,
        mask: torch.Tensor,
    ) -> torch.Tensor:
        """Evaluate the differentiable illegal transition penalty over predicted label distributions.

        Computes token-level softmax probabilities across class logits, evaluates the expected
        probability mass assigned to illegal BIO transitions across adjacent token pairs $(y_{t-1}, y_t)$,
        and returns the scaled mean penalty over valid transitions.

        Args:
            logits: Output classification logits of shape `(batch_size, seq_len, num_classes)`.
            mask: Boolean mask of shape `(batch_size, seq_len)` where True indicates valid locations.

        Returns:
            Scalar differentiable penalty loss tensor.
        """
        if logits.size(1) < 2:
            return logits.sum() * 0.0

        # Class probabilities: (B, T, C)
        probs = torch.softmax(logits, dim=-1)

        # Shifted consecutive distributions: prev = P(y_{t-1}), curr = P(y_t)
        prev_probs = probs[:, :-1, :]  # (B, T - 1, C)
        curr_probs = probs[:, 1:, :]  # (B, T - 1, C)

        # Expected illegal transition probability at each step: sum_{i,j} P(y_{t-1}=i) M_{i,j} P(y_t=j)
        illegal_matrix = self.illegal_matrix.to(dtype=probs.dtype)  # type: ignore
        step_illegal_prob = (torch.matmul(prev_probs, illegal_matrix) * curr_probs).sum(dim=-1)  # (B, T - 1)

        # Validity mask requiring both t-1 and t to be valid non-padding positions
        bool_mask = mask.bool()
        valid = (bool_mask[:, :-1] & bool_mask[:, 1:]).to(dtype=probs.dtype)

        total_pairs = valid.sum().clamp(min=1.0)
        penalty_value = self.penalty * ((step_illegal_prob * valid).sum() / total_pairs)
        return penalty_value
