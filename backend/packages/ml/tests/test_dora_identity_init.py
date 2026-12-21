"""Story 041: DoRA activation adapters leave the frozen model unchanged at the start of training."""

from typing import Callable

import pytest
import torch
import torch.nn as nn
import torch.nn.functional as F

from lang3s.ml.layer.adapter import (
    DoRA,
    DoRAActivationAdapter,
    DoRAActivationAdapterForSequence,
    LoRA,
    LoRAActivationAdapter,
    ParallelLoRAAndDoRAActivationAdapterForSequence,
)

HIDDEN = 64
NORMS = [0.1, 1.0, 10.0, 100.0]
ATOL = 1e-5


def _rows_with_norms(norms: list[float], hidden: int = HIDDEN, seed: int = 0) -> torch.Tensor:
    """Random float32 rows of shape (len(norms), hidden), each rescaled to exactly the given L2 norm."""
    generator = torch.Generator().manual_seed(seed)
    rows = torch.randn(len(norms), hidden, generator=generator)
    rows = rows / rows.norm(dim=-1, keepdim=True)
    return rows * torch.tensor(norms).unsqueeze(-1)


def _sequence_with_norm(norm: float, batch: int = 2, seq: int = 5, hidden: int = HIDDEN, seed: int = 0) -> torch.Tensor:
    """Random (batch, seq, hidden) tensor where every token vector has exactly the given L2 norm."""
    generator = torch.Generator().manual_seed(seed)
    x = torch.randn(batch, seq, hidden, generator=generator)
    return x / x.norm(dim=-1, keepdim=True) * norm


def _make_dora() -> nn.Module:
    return DoRAActivationAdapter(hidden_size=HIDDEN, rank=8, dropout=0.0)


def _make_dora_sequence() -> nn.Module:
    return DoRAActivationAdapterForSequence(hidden_size=HIDDEN, rank=8, dropout=0.0)


def _make_parallel() -> nn.Module:
    return ParallelLoRAAndDoRAActivationAdapterForSequence(hidden_size=HIDDEN, dropout=0.0)


DORA_FACTORIES: list[Callable[[], nn.Module]] = [_make_dora, _make_dora_sequence, _make_parallel]
DORA_IDS = ["dora", "dora_sequence", "parallel"]


def _up_weights(adapter: nn.Module) -> dict[str, nn.Parameter]:
    """The zero-initialized up-projection weights of a DoRA adapter, keyed by attribute name."""
    names = ["up_lora", "up_dora"] if isinstance(adapter, ParallelLoRAAndDoRAActivationAdapterForSequence) else ["up"]
    weights: dict[str, nn.Parameter] = {}
    for name in names:
        layer = getattr(adapter, name)
        assert isinstance(layer, nn.Linear)
        weights[f"{name}.weight"] = layer.weight
    return weights


def _magnitude(adapter: nn.Module) -> nn.Parameter:
    magnitude = getattr(adapter, "magnitude")
    assert isinstance(magnitude, nn.Parameter)
    return magnitude


# AC1: a new DoRAActivationAdapter returns its input unchanged for norms between 0.1 and 100


@pytest.mark.parametrize("norm", NORMS)
def test_dora_adapter_identity_at_init_2d(norm: float) -> None:
    torch.manual_seed(0)
    adapter = _make_dora()
    x = _rows_with_norms([norm] * 4)

    out = adapter(x)

    assert out.shape == x.shape
    torch.testing.assert_close(out, x, atol=ATOL, rtol=0.0)


def test_dora_adapter_identity_at_init_mixed_norm_rows() -> None:
    torch.manual_seed(0)
    adapter = _make_dora()
    x = _rows_with_norms(NORMS)

    torch.testing.assert_close(adapter(x), x, atol=ATOL, rtol=0.0)


@pytest.mark.parametrize("norm", NORMS)
def test_dora_adapter_identity_at_init_3d(norm: float) -> None:
    torch.manual_seed(0)
    adapter = _make_dora()
    x = _sequence_with_norm(norm)

    out = adapter(x)

    assert out.shape == x.shape
    torch.testing.assert_close(out, x, atol=ATOL, rtol=0.0)


# AC1 (extension approved for this story): the sequence DoRA adapter also passes its input through at init


@pytest.mark.parametrize("norm", NORMS)
def test_dora_sequence_adapter_identity_at_init(norm: float) -> None:
    torch.manual_seed(0)
    adapter = _make_dora_sequence()
    x = _sequence_with_norm(norm)

    out = adapter(x)

    assert out.shape == x.shape
    torch.testing.assert_close(out, x, atol=ATOL, rtol=0.0)


# AC2: a new parallel LoRA + DoRA adapter returns its input unchanged


@pytest.mark.parametrize("norm", NORMS)
def test_parallel_adapter_identity_at_init_default_gates(norm: float) -> None:
    torch.manual_seed(0)
    adapter = _make_parallel()
    x = _sequence_with_norm(norm)

    out = adapter(x)

    assert out.shape == x.shape
    torch.testing.assert_close(out, x, atol=ATOL, rtol=0.0)


@pytest.mark.parametrize("norm", NORMS)
@pytest.mark.parametrize(("init_lora_weight", "init_dora_weight"), [(2.0, -1.0), (-1.0, 2.0), (0.0, 0.0)])
def test_parallel_adapter_identity_at_init_custom_gates(
    norm: float, init_lora_weight: float, init_dora_weight: float
) -> None:
    torch.manual_seed(0)
    adapter = ParallelLoRAAndDoRAActivationAdapterForSequence(
        hidden_size=HIDDEN,
        dropout=0.0,
        init_lora_weight=init_lora_weight,
        init_dora_weight=init_dora_weight,
    )
    x = _sequence_with_norm(norm)

    torch.testing.assert_close(adapter(x), x, atol=ATOL, rtol=0.0)


# AC1/AC2: identity holds with default constructor args (dropout=0.1) in train mode, because dropout
# sits before the zero-initialized up projection


DEFAULT_FACTORIES: list[Callable[[], nn.Module]] = [
    lambda: DoRAActivationAdapter(hidden_size=HIDDEN),
    lambda: DoRAActivationAdapterForSequence(hidden_size=HIDDEN),
    lambda: ParallelLoRAAndDoRAActivationAdapterForSequence(hidden_size=HIDDEN),
]


@pytest.mark.parametrize("norm", NORMS)
@pytest.mark.parametrize("factory", DEFAULT_FACTORIES, ids=DORA_IDS)
def test_identity_at_init_with_default_dropout_in_train_mode(factory: Callable[[], nn.Module], norm: float) -> None:
    torch.manual_seed(0)
    adapter = factory()
    adapter.train()
    x = _sequence_with_norm(norm)

    out = adapter(x)

    assert adapter.training
    assert out.shape == x.shape
    torch.testing.assert_close(out, x, atol=ATOL, rtol=0.0)


# AC3: after one optimizer step on a non-zero loss, the adapter output differs from its input


@pytest.mark.parametrize("optimizer_cls", [torch.optim.SGD, torch.optim.Adam], ids=["sgd", "adam"])
@pytest.mark.parametrize("factory", DORA_FACTORIES, ids=DORA_IDS)
def test_one_optimizer_step_moves_output_away_from_input(
    factory: Callable[[], nn.Module], optimizer_cls: type[torch.optim.SGD] | type[torch.optim.Adam]
) -> None:
    torch.manual_seed(0)
    adapter = factory()
    x = _sequence_with_norm(1.0, seed=1)
    target = _sequence_with_norm(1.0, seed=2)
    optimizer = optimizer_cls(adapter.parameters(), lr=1e-1)
    magnitude_before = _magnitude(adapter).detach().clone()
    up_before = {name: weight.detach().clone() for name, weight in _up_weights(adapter).items()}

    loss = F.mse_loss(adapter(x), target)
    assert loss.item() > 0.0
    optimizer.zero_grad()
    loss.backward()
    optimizer.step()

    with torch.no_grad():
        out = adapter(x)
    assert torch.isfinite(out).all()
    assert not torch.allclose(out, x, atol=ATOL, rtol=0.0)
    # The DoRA magnitude learns, and for the parallel adapter the DoRA branch's up projection learns too
    assert not torch.equal(_magnitude(adapter).detach(), magnitude_before), "magnitude did not change"
    if isinstance(adapter, ParallelLoRAAndDoRAActivationAdapterForSequence):
        up_dora_after = _up_weights(adapter)["up_dora.weight"].detach()
        assert not torch.equal(up_dora_after, up_before["up_dora.weight"]), "up_dora.weight did not change"


# AC4: a zero input row returns zeros, not NaN, in float32 and float16


def _batch_with_zero_row(dtype: torch.dtype) -> torch.Tensor:
    """(batch=1, seq=4, hidden) tensor: tokens 0 and 2 are non-zero, token 1 is all zeros, token 3 is non-zero."""
    rows = _rows_with_norms([1.0, 0.0, 10.0, 0.5], seed=3)
    rows[1] = 0.0
    return rows.unsqueeze(0).to(dtype)


@pytest.mark.parametrize("dtype", [torch.float32, torch.float16], ids=["float32", "float16"])
@pytest.mark.parametrize("factory", DORA_FACTORIES, ids=DORA_IDS)
def test_zero_row_returns_zeros_without_nan(factory: Callable[[], nn.Module], dtype: torch.dtype) -> None:
    torch.manual_seed(0)
    adapter = factory().to(dtype)
    x = _batch_with_zero_row(dtype)

    with torch.no_grad():
        out = adapter(x)

    assert out.dtype == dtype
    assert torch.isfinite(out).all(), "output contains NaN or Inf"
    assert torch.equal(out[0, 1], torch.zeros(HIDDEN, dtype=dtype))
    # Non-zero rows still pass through unchanged (looser tolerance for float16 precision)
    atol = ATOL if dtype == torch.float32 else 1e-2
    rtol = 0.0 if dtype == torch.float32 else 1e-2
    keep = [0, 2, 3]
    torch.testing.assert_close(out[0, keep].float(), x[0, keep].float(), atol=atol, rtol=rtol)


@pytest.mark.parametrize("dtype", [torch.float32, torch.float16], ids=["float32", "float16"])
def test_dora_adapter_zero_row_2d_input(dtype: torch.dtype) -> None:
    torch.manual_seed(0)
    adapter = _make_dora().to(dtype)
    x = _batch_with_zero_row(dtype)[0]

    with torch.no_grad():
        out = adapter(x)

    assert torch.isfinite(out).all()
    assert torch.equal(out[1], torch.zeros(HIDDEN, dtype=dtype))


@pytest.mark.parametrize("dtype", [torch.float32, torch.float16], ids=["float32", "float16"])
@pytest.mark.parametrize("factory", DORA_FACTORIES, ids=DORA_IDS)
def test_zero_row_gradients_are_finite(factory: Callable[[], nn.Module], dtype: torch.dtype) -> None:
    torch.manual_seed(0)
    adapter = factory().to(dtype)
    x = _batch_with_zero_row(dtype)

    out = adapter(x)
    out.float().sum().backward()

    required = {"magnitude": _magnitude(adapter), **_up_weights(adapter)}
    for name, param in required.items():
        assert param.grad is not None, f"missing gradient for {name}"
        assert torch.isfinite(param.grad).all(), f"non-finite gradient for {name}"

    for name, param in adapter.named_parameters():
        if param.grad is not None:
            assert torch.isfinite(param.grad).all(), f"non-finite gradient for {name}"


# AC5: the existing LoRA adapter results are unchanged


@pytest.mark.parametrize("norm", NORMS)
def test_lora_activation_adapter_identity_at_init(norm: float) -> None:
    torch.manual_seed(0)
    adapter = LoRAActivationAdapter(hidden_size=HIDDEN, rank=8, dropout=0.0, alpha=16)
    x = _sequence_with_norm(norm)

    torch.testing.assert_close(adapter(x), x, atol=ATOL, rtol=0.0)


def test_lora_activation_adapter_matches_hand_computed_residual() -> None:
    torch.manual_seed(0)
    adapter = LoRAActivationAdapter(hidden_size=HIDDEN, rank=8, dropout=0.0, alpha=16)
    down, up = adapter.adapter[0], adapter.adapter[2]
    assert isinstance(down, nn.Linear) and isinstance(up, nn.Linear)
    with torch.no_grad():
        up.weight.copy_(torch.linspace(-0.5, 0.5, up.weight.numel()).reshape(up.weight.shape))
    x = _sequence_with_norm(3.0)

    expected = x + (16 / 8) * (x @ down.weight.T @ up.weight.T)

    with torch.no_grad():
        out = adapter(x)
    assert adapter.scaling == 2.0
    torch.testing.assert_close(out, expected, atol=ATOL, rtol=1e-5)
    assert not torch.allclose(out, x, atol=ATOL)


@pytest.mark.parametrize("bias", [True, False], ids=["bias", "no_bias"])
def test_lora_linear_wrapper_matches_hand_computed_output(bias: bool) -> None:
    torch.manual_seed(0)
    base = nn.Linear(HIDDEN, 32, bias=bias)
    lora = LoRA(base, rank=4, alpha=8)
    with torch.no_grad():
        lora.lora_B.copy_(torch.linspace(-0.3, 0.3, lora.lora_B.numel()).reshape(lora.lora_B.shape))
    x = _sequence_with_norm(2.0)

    expected = F.linear(x, base.weight, base.bias) + (8 / 4) * (x @ lora.lora_A.T @ lora.lora_B.T)

    with torch.no_grad():
        out = lora(x)
    assert out.shape == (2, 5, 32)
    torch.testing.assert_close(out, expected, atol=ATOL, rtol=1e-5)


def test_lora_linear_wrapper_matches_base_layer_at_init() -> None:
    torch.manual_seed(0)
    base = nn.Linear(HIDDEN, 32)
    lora = LoRA(base, rank=4, alpha=8)
    x = _sequence_with_norm(5.0)

    with torch.no_grad():
        torch.testing.assert_close(lora(x), base(x), atol=ATOL, rtol=0.0)


def test_dora_linear_wrapper() -> None:
    base_linear = nn.Linear(32, 16)
    dora_layer = DoRA(base_linear, rank=4, alpha=8)
    x = torch.randn(3, 32)

    out = dora_layer(x)
    assert out.shape == (3, 16)
    out.sum().backward()
    assert dora_layer.lora_A.grad is not None
    assert dora_layer.lora_B.grad is not None
    assert dora_layer.m.grad is not None
