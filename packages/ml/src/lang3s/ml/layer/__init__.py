"""Custom neural network layers and fine-tuning modules for Lang3s.

Includes:
- Parameter-Efficient Fine-Tuning adapters (LoRA, DoRA, and hybrid parallel adapters).
- Hardware-portable local sliding-window attention mechanisms.
- Multilayer perceptron classification heads.
- Normalized semantic projection heads.
"""

from .adapter import (
    DoRA,
    DoRAActivationAdapter,
    DoRAActivationAdapterForSequence,
    LoRA,
    LoRAActivationAdapter,
    ParallelLoRAAndDoRAActivationAdapterForSequence,
)
from .attention import FastLocalWindowAttention, LocalWindowAttention
from .mlp import MLPClassificationHead
from .projection import SemanticProjectionHead

__all__ = [
    "LoRA",
    "DoRA",
    "LoRAActivationAdapter",
    "DoRAActivationAdapter",
    "DoRAActivationAdapterForSequence",
    "ParallelLoRAAndDoRAActivationAdapterForSequence",
    "FastLocalWindowAttention",
    "LocalWindowAttention",
    "MLPClassificationHead",
    "SemanticProjectionHead",
]
