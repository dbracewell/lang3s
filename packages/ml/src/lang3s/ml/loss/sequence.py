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
        prefixes = []
        types = []

        for lbl in idx2label.values():
            if lbl == "O":
                prefixes.append(0)  # O = 0
                types.append(-1)    # No entity type
            else:
                p, t = lbl.split("-")
                prefixes.append(1 if p == "B" else 2)  # B = 1, I = 2
                types.append(hash(t) % 997)            # Deterministic bucketed type ID

        self.register_buffer("prefix_ids", torch.tensor(prefixes))
        self.register_buffer("type_ids", torch.tensor(types))

    def forward(
        self,
        logits: torch.Tensor,
        mask: torch.Tensor,
    ) -> torch.Tensor:
        """Evaluate the illegal transition penalty over predicted label sequences.

        Takes argmax predictions across class logits, aligns adjacent token pairs $(y_{t-1}, y_t)$,
        checks for illegal BIO grammar violations, and computes the penalized ratio over valid tokens.

        Args:
            logits: Output classification logits of shape `(batch_size, seq_len, num_classes)`.
            mask: Boolean mask of shape `(batch_size, seq_len)` where True indicates valid locations.

        Returns:
            Scalar penalty loss tensor.
        """
        # Argmax class predictions: (B, T)
        pred = logits.argmax(dim=-1)

        # Shifted consecutive pairs: prev = y_{t-1}, curr = y_t
        prev = pred[:, :-1]  # (B, T - 1)
        curr = pred[:, 1:]   # (B, T - 1)

        # Validity mask ignoring t = 0 and masked padding
        valid = mask[:, 1:]

        # Lookup prefix and type codes (vectorized on GPU): (B, T - 1)
        prev_prefix = self.prefix_ids[prev]  # type: ignore
        curr_prefix = self.prefix_ids[curr]  # type: ignore

        prev_type = self.type_ids[prev]      # type: ignore
        curr_type = self.type_ids[curr]      # type: ignore

        # 1. Check if current token has prefix I (prefix code 2)
        curr_is_I = curr_prefix == 2

        # 2. Check if previous token was O (prefix code 0) -> O -> I-X is illegal
        prev_is_O = prev_prefix == 0
        illegal_O_to_I = curr_is_I & prev_is_O

        # 3. Check if previous token was B or I and entity type changed -> B-Y/I-Y -> I-X is illegal
        prev_is_B_or_I = (prev_prefix == 1) | (prev_prefix == 2)
        type_mismatch = prev_type != curr_type
        illegal_type = curr_is_I & prev_is_B_or_I & type_mismatch

        # Combine illegal flags and mask out invalid positions
        illegal = (illegal_O_to_I | illegal_type) & valid

        # Calculate penalized ratio
        num_illegal = illegal.sum()
        total_pairs = valid.sum().clamp(min=1)

        penalty_value = self.penalty * (num_illegal.float() / total_pairs.float())
        return penalty_value
