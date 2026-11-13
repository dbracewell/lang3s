import torch

from lang3s.ml.layer.mlp import MLPClassificationHead
from lang3s.ml.layer.projection import SemanticProjectionHead


def test_mlp_classification_head():
    head = MLPClassificationHead(hidden=64, num_labels=5, dropout=0.1)

    # 3D tensor input (batch, seq_len, hidden)
    x3 = torch.randn(2, 8, 64)
    out3 = head(x3)
    assert out3.shape == (2, 8, 5)

    # 2D tensor input (batch, hidden)
    x2 = torch.randn(4, 64)
    out2 = head(x2)
    assert out2.shape == (4, 5)

    # Gradient flow
    loss = out3.sum()
    loss.backward()
    for param in head.parameters():
        assert param.grad is not None


def test_semantic_projection_head():
    proj = SemanticProjectionHead(input_dim=64, output_dim=32, hidden_dim=48)
    x = torch.randn(3, 10, 64)
    out = proj(x)

    assert out.shape == (3, 10, 32)
    # Output vectors must be L2-normalized (norm approx 1.0)
    norms = torch.linalg.norm(out, dim=-1)
    assert torch.allclose(norms, torch.ones_like(norms), atol=1e-5)

    # Gradient flow
    loss = out.sum()
    loss.backward()
    for param in proj.parameters():
        assert param.grad is not None
