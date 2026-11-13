import torch
import torch.nn as nn

from lang3s.ml.layer.adapter import (
    DoRA,
    DoRAActivationAdapter,
    DoRAActivationAdapterForSequence,
    LoRA,
    LoRAActivationAdapter,
    ParallelLoRAAndDoRAActivationAdapterForSequence,
)


def test_lora_activation_adapter_forward_and_identity_at_init():
    adapter = LoRAActivationAdapter(hidden_size=64, rank=8, dropout=0.0, alpha=16)
    x = torch.randn(2, 10, 64)
    # At initialization, up-projection weights are 0, so adapter(x) should equal x
    out = adapter(x)
    assert out.shape == x.shape
    assert torch.allclose(out, x, atol=1e-5)

    # Gradients should flow through adapter weights
    loss = out.sum()
    loss.backward()
    for param in adapter.parameters():
        assert param.grad is not None


def test_dora_activation_adapter_forward():
    adapter = DoRAActivationAdapter(hidden_size=32, rank=4, dropout=0.0)
    x = torch.randn(4, 32)
    out = adapter(x)
    assert out.shape == x.shape
    loss = out.sum()
    loss.backward()
    assert adapter.magnitude.grad is not None


def test_dora_sequence_adapter_forward():
    adapter = DoRAActivationAdapterForSequence(hidden_size=32, rank=4, dropout=0.0)
    x = torch.randn(2, 8, 32)
    out = adapter(x)
    assert out.shape == (2, 8, 32)
    assert adapter.magnitude.shape == (32,)


def test_parallel_lora_and_dora_sequence_adapter():
    adapter = ParallelLoRAAndDoRAActivationAdapterForSequence(hidden_size=32, rank_lora=4, rank_dora=4, dropout=0.0)
    x = torch.randn(2, 6, 32)
    out = adapter(x)
    assert out.shape == (2, 6, 32)
    loss = out.sum()
    loss.backward()
    assert adapter.gate_lora.grad is not None
    assert adapter.gate_dora.grad is not None


def test_lora_linear_wrapper():
    base_linear = nn.Linear(32, 16)
    lora_layer = LoRA(base_linear, rank=4, alpha=8)
    x = torch.randn(3, 32)

    # Initial output should equal original linear output because LoRA B is zero-initialized
    out = lora_layer(x)
    expected = base_linear(x)
    assert out.shape == (3, 16)
    assert torch.allclose(out, expected, atol=1e-5)

    # Check gradient flow: base_linear parameters should be frozen, lora trainable
    loss = out.sum()
    loss.backward()
    assert lora_layer.lora_A.grad is not None
    assert lora_layer.lora_B.grad is not None


def test_dora_linear_wrapper():
    base_linear = nn.Linear(32, 16)
    dora_layer = DoRA(base_linear, rank=4, alpha=8)
    x = torch.randn(3, 32)

    out = dora_layer(x)
    assert out.shape == (3, 16)
    loss = out.sum()
    loss.backward()
    assert dora_layer.lora_A.grad is not None
    assert dora_layer.lora_B.grad is not None
    assert dora_layer.m.grad is not None
