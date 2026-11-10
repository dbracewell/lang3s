# Lang3s ML (`lang3s-ml`)

Machine learning components, PyTorch layers, fine-tuning adapters (LoRA / DoRA), hardware-accelerated local attention mechanisms, focal and sequence transition losses, and mathematical utilities for the Lang3s ecosystem.

---

## Overview

`lang3s-ml` provides neural network building blocks and specialized objectives for NLP representation learning, token classification, sequence labeling (NER, chunking, POS), and dense semantic embeddings.

- **PEFT Adapters (`layer/adapter.py`)**:
  - `LoRAActivationAdapter` & `DoRAActivationAdapter`: Low-rank adaptation in activation space for frozen encoder backbones.
  - `DoRAActivationAdapterForSequence`: DoRA adaptation customized for 3D token sequences with learned per-feature magnitude vectors.
  - `ParallelLoRAAndDoRAActivationAdapterForSequence`: Parallel LoRA and DoRA branches combined via learned softmax gating.
  - `LoRA` & `DoRA`: Standard layer augmentation wrapping `nn.Linear` layers.
- **Hardware-Portable Local Attention (`layer/attention.py`)**:
  - `FastLocalWindowAttention`: Fast sliding-window multi-head attention using `torch.roll` without convolutions or `unfold()`, running natively across Apple Silicon MPS, CUDA, and CPU.
  - `LocalWindowAttention`: Index-gathered windowed attention.
- **Classification & Projection Heads (`layer/mlp.py`, `layer/projection.py`)**:
  - `MLPClassificationHead`: Deep 3-layer MLP classifier with LayerNorm, GELU, and Kaiming uniform initialization.
  - `SemanticProjectionHead`: Projects encoder hidden states into an L2-normalized unit sphere for semantic retrieval.
- **Loss Functions (`loss/`)**:
  - `FocalLoss` & `MaskedFocalLoss`: Multi-class, binary, and multi-label Focal Loss mitigating extreme label imbalance with `ignore_index` support.
  - `TransitionPenaltyLoss`: Vectorized BIO sequence transition penalty enforcing valid entity boundaries without a CRF.
- **Data Augmentation (`augmentation/mixup.py`)**:
  - `Mixup`: Convex interpolation of input representations and blended cross-entropy loss evaluation.
- **Vector Mathematics (`extra/math.py`)**:
  - Linear range remapping, cosine similarity, L2 vector normalization with epsilon stabilization, and weighted averaging.

---

## Architecture & Module Organization

```
packages/ml/src/lang3s/ml/
├── __init__.py           # Package overview
│
├── augmentation/         # Representation augmentation
│   ├── __init__.py       # Exports Mixup
│   └── mixup.py          # Mixup augmentation module & loss
│
├── extra/                # Mathematical utilities
│   └── math.py           # Cosine similarity, L2 normalization, remapping
│
├── layer/                # Custom PyTorch neural network layers
│   ├── __init__.py       # Layer exports
│   ├── adapter.py        # LoRA & DoRA adapters (linear & activation space)
│   ├── attention.py      # FastLocalWindowAttention & LocalWindowAttention
│   ├── mlp.py            # MLPClassificationHead
│   └── projection.py     # SemanticProjectionHead
│
└── loss/                 # Loss functions and sequence penalties
    ├── __init__.py       # Loss exports
    ├── focal.py          # FocalLoss & MaskedFocalLoss
    └── sequence.py       # TransitionPenaltyLoss (vectorized BIO constraints)
```

---

## Usage Examples

### 1. Sliding-Window Local Attention

```python
import torch
from lang3s.ml.layer.attention import FastLocalWindowAttention

# (batch_size=4, seq_len=128, hidden_size=768)
x = torch.randn(4, 128, 768)
mask = torch.ones(4, 128, dtype=torch.bool)

# Window radius of 3 tokens (window size of 2*3 + 1 = 7)
attention = FastLocalWindowAttention(hidden_size=768, num_heads=4, window_radius=3)
out = attention(x, mask=mask)
print(out.shape)  # torch.Size([4, 128, 768])
```

### 2. Parallel LoRA + DoRA Sequence Adapter

```python
import torch
from lang3s.ml.layer.adapter import ParallelLoRAAndDoRAActivationAdapterForSequence

adapter = ParallelLoRAAndDoRAActivationAdapterForSequence(
    hidden_size=768,
    rank_lora=8,
    rank_dora=8,
)
x = torch.randn(2, 64, 768)
adapted_x = adapter(x)
print(adapted_x.shape)  # torch.Size([2, 64, 768])
```

### 3. BIO Transition Penalty Loss

```python
import torch
from lang3s.ml.loss.sequence import TransitionPenaltyLoss

idx2label = {0: "O", 1: "B-PER", 2: "I-PER", 3: "B-ORG", 4: "I-ORG"}
loss_fn = TransitionPenaltyLoss(idx2label=idx2label, penalty=0.1)

logits = torch.randn(2, 10, 5)  # (batch, seq_len, classes)
mask = torch.ones(2, 10, dtype=torch.bool)

penalty = loss_fn(logits, mask)
print(penalty.item())
```

### 4. Vector Normalization & Cosine Similarity

```python
import numpy as np
from lang3s.ml.extra.math import cosine, normalize

v1 = np.random.randn(768)
v2 = np.random.randn(768)

norm_v1 = normalize(v1)
sim = cosine(norm_v1, v2)
print(f"Cosine similarity: {sim:.4f}")
```
