"""Loss functions and sequence transition objectives for Lang3s.

Includes:
- Focal loss and masked focal loss for handling extreme class imbalance.
- BIO sequence labeling transition penalty loss.
"""

from .focal import FocalLoss, MaskedFocalLoss
from .sequence import TransitionPenaltyLoss

__all__ = ["FocalLoss", "MaskedFocalLoss", "TransitionPenaltyLoss"]
