"""Data augmentation techniques for neural network training in Lang3s.

Provides data augmentation strategies such as Mixup for regularizing representation learning.
"""

from .mixup import Mixup

__all__ = ["Mixup"]
