"""Unit tests for FocalLoss and MaskedFocalLoss."""

import pytest
import torch
import torch.nn.functional as F

from lang3s.ml.loss.focal import FocalLoss, MaskedFocalLoss

LOSS_CLASSES = [FocalLoss, MaskedFocalLoss]


def _seeded_logits(*shape: int, seed: int = 0) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed)
    return torch.randn(*shape, generator=generator)


def _seeded_targets(high: int, *shape: int, seed: int = 1) -> torch.Tensor:
    generator = torch.Generator().manual_seed(seed)
    return torch.randint(0, high, shape, generator=generator)


def test_focal_loss_multiclass_valid_alpha_and_device_transfer():
    weights = torch.tensor([0.1, 0.4, 0.3, 0.2], device="cpu")
    loss_fn = FocalLoss(alpha=weights, loss_type="multiclass", reduction="mean")
    logits = _seeded_logits(8, 4)
    targets = torch.tensor([0, 1, 2, 3, 0, 1, 2, 3])

    loss = loss_fn(logits, targets)
    assert loss.ndim == 0 and torch.isfinite(loss) and loss.item() > 0

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    loss_dev = FocalLoss(alpha=torch.tensor([0.2, 0.5, 0.3], device="cpu"), loss_type="multiclass")(
        torch.randn(4, 3, device=device), torch.tensor([0, 1, 2, 0], device=device)
    )
    assert loss_dev.device.type == device and torch.isfinite(loss_dev)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("shape", [(4, 3), (2, 5, 3)])
def test_default_multiclass_returns_finite_scalar(loss_cls: type[torch.nn.Module], shape: tuple[int, ...]) -> None:
    logits = _seeded_logits(*shape)
    targets = _seeded_targets(3, *shape[:-1])
    loss = loss_cls()(logits, targets)
    assert loss.ndim == 0 and torch.isfinite(loss)


def test_focal_loss_3d_sequence_logits_with_per_class_alpha() -> None:
    logits = _seeded_logits(2, 5, 3)
    alpha = torch.tensor([0.2, 0.3, 0.5])
    loss_mc = FocalLoss(alpha=alpha, loss_type="multiclass")(logits, _seeded_targets(3, 2, 5))
    assert loss_mc.ndim == 0 and torch.isfinite(loss_mc)

    loss_ml = FocalLoss(alpha=alpha, loss_type="multilabel")(logits, _seeded_targets(2, 2, 5, 3).float())
    assert loss_ml.ndim == 0 and torch.isfinite(loss_ml)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("reduction", ["mean", "sum", "none"])
@pytest.mark.parametrize("alpha", [0.25, 0.5, 2, torch.tensor(0.4)])
def test_scalar_alpha_is_uniform_weight_in_multiclass(
    loss_cls: type[torch.nn.Module], reduction: str, alpha: float | torch.Tensor
) -> None:
    logits = _seeded_logits(6, 3)
    targets = torch.tensor([0, 1, 2, 2, 1, 0])

    weighted = loss_cls(alpha=alpha, loss_type="multiclass", reduction=reduction)(logits, targets)
    unweighted = loss_cls(alpha=None, loss_type="multiclass", reduction=reduction)(logits, targets)

    scale = alpha.item() if isinstance(alpha, torch.Tensor) else alpha
    torch.testing.assert_close(weighted, scale * unweighted)


@pytest.mark.parametrize("reduction", ["mean", "sum", "none"])
@pytest.mark.parametrize(
    ("logits_shape", "targets"),
    [
        ((6, 3), torch.tensor([0, -100, 2, 1, -100, 0])),
        ((2, 5, 3), torch.tensor([[0, 1, -100, 2, 1], [-100, -100, 2, 0, 1]])),
    ],
)
def test_masked_scalar_alpha_is_uniform_weight_with_ignored_targets(
    reduction: str, logits_shape: tuple[int, ...], targets: torch.Tensor
) -> None:
    logits = _seeded_logits(*logits_shape, seed=2)

    weighted = MaskedFocalLoss(alpha=0.25, loss_type="multiclass", reduction=reduction)(logits, targets)
    unweighted = MaskedFocalLoss(alpha=None, loss_type="multiclass", reduction=reduction)(logits, targets)

    torch.testing.assert_close(weighted, 0.25 * unweighted)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("alpha_len", [1, 2, 4])
def test_per_class_alpha_length_mismatch_raises(loss_cls: type[torch.nn.Module], alpha_len: int) -> None:
    loss_fn = loss_cls(alpha=torch.full((alpha_len,), 0.5), loss_type="multiclass")
    logits = _seeded_logits(4, 3)
    targets = torch.tensor([0, 1, 2, 0])

    with pytest.raises(
        ValueError,
        match=rf"Expected alpha to have 3 elements for multiclass loss, but got {alpha_len}",
    ):
        loss_fn(logits, targets)


def _reference_sigmoid_focal(logits: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
    bce = F.binary_cross_entropy_with_logits(logits, targets, reduction="none")
    p = torch.sigmoid(logits)
    pt = p * targets + (1 - p) * (1 - targets)
    alpha_t = 0.25 * targets + 0.75 * (1 - targets)
    return (alpha_t * (1 - pt) ** 2 * bce).mean()


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_default_alpha_binary_matches_reference(loss_cls: type[torch.nn.Module]) -> None:
    logits = _seeded_logits(8, seed=3)
    targets = _seeded_targets(2, 8, seed=4).float()
    torch.testing.assert_close(loss_cls(loss_type="binary")(logits, targets), _reference_sigmoid_focal(logits, targets))


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("shape", [(4, 3), (2, 5, 3)])
def test_default_alpha_multilabel_matches_reference(loss_cls: type[torch.nn.Module], shape: tuple[int, ...]) -> None:
    logits = _seeded_logits(*shape, seed=5)
    targets = _seeded_targets(2, *shape, seed=6).float()
    torch.testing.assert_close(
        loss_cls(loss_type="multilabel")(logits, targets), _reference_sigmoid_focal(logits, targets)
    )


@pytest.mark.parametrize("shape", [(4, 3), (2, 5, 3)])
def test_focal_loss_gamma_zero_no_alpha_equals_cross_entropy(shape: tuple[int, ...]) -> None:
    logits = _seeded_logits(*shape, seed=7)
    targets = _seeded_targets(3, *shape[:-1], seed=8)
    loss = FocalLoss(gamma=0.0, alpha=None, loss_type="multiclass")(logits, targets)
    expected = F.cross_entropy(logits.reshape(-1, 3), targets.reshape(-1))
    torch.testing.assert_close(loss, expected, atol=1e-6, rtol=0.0)


def test_masked_focal_loss_gamma_zero_no_alpha_equals_cross_entropy_with_ignore_index() -> None:
    logits = _seeded_logits(2, 5, 3, seed=9)
    targets = torch.tensor([[0, -100, 2, 1, 1], [2, 0, -100, -100, 1]])
    loss = MaskedFocalLoss(gamma=0.0, alpha=None, loss_type="multiclass")(logits, targets)
    expected = F.cross_entropy(logits.reshape(-1, 3), targets.reshape(-1), ignore_index=-100)
    torch.testing.assert_close(loss, expected, atol=1e-6, rtol=0.0)


def test_masked_focal_loss_multilabel_custom_ignore_and_all_masked_backward():
    loss_fn = MaskedFocalLoss(alpha=torch.tensor([0.2, 0.8]), loss_type="multilabel", ignore_index=-1)
    logits = torch.randn(3, 2, requires_grad=True)
    targets = torch.tensor([[1.0, -1.0], [-1.0, 0.0], [0.0, 1.0]])
    loss = loss_fn(logits, targets)
    assert not torch.isnan(loss)
    loss.backward()

    logits2 = torch.randn(2, 3, requires_grad=True)
    targets2 = torch.full((2,), -100, dtype=torch.long)
    loss2 = MaskedFocalLoss(alpha=None, loss_type="multiclass", ignore_index=-100)(logits2, targets2)
    assert loss2.item() == 0.0
    loss2.backward()
