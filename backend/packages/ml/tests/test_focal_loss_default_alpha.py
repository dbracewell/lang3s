"""Story 040: FocalLoss and MaskedFocalLoss work with their default alpha for multi-class problems."""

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


# AC1: default settings work for multi-class problems


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_default_multiclass_returns_finite_scalar(loss_cls: type[torch.nn.Module]) -> None:
    logits = _seeded_logits(4, 3)
    targets = torch.tensor([0, 1, 2, 1])

    loss = loss_cls()(logits, targets)

    assert loss.ndim == 0
    assert torch.isfinite(loss)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_default_multiclass_sequence_logits_returns_finite_scalar(loss_cls: type[torch.nn.Module]) -> None:
    logits = _seeded_logits(2, 5, 3)
    targets = _seeded_targets(3, 2, 5)

    loss = loss_cls()(logits, targets)

    assert loss.ndim == 0
    assert torch.isfinite(loss)


def test_default_masked_multiclass_with_ignored_targets_returns_finite_scalar() -> None:
    logits = _seeded_logits(2, 5, 3)
    targets = torch.tensor([[0, 1, -100, 2, 1], [-100, -100, 2, 0, 1]])

    loss = MaskedFocalLoss()(logits, targets)

    assert loss.ndim == 0
    assert torch.isfinite(loss)


# AC2: scalar alpha applies the same weight to every class


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("reduction", ["mean", "sum", "none"])
@pytest.mark.parametrize("alpha", [0.25, 0.5, 2])
def test_scalar_alpha_is_uniform_weight_in_multiclass(
    loss_cls: type[torch.nn.Module], reduction: str, alpha: float
) -> None:
    logits = _seeded_logits(6, 3)
    targets = torch.tensor([0, 1, 2, 2, 1, 0])

    weighted = loss_cls(alpha=alpha, loss_type="multiclass", reduction=reduction)(logits, targets)
    unweighted = loss_cls(alpha=None, loss_type="multiclass", reduction=reduction)(logits, targets)

    torch.testing.assert_close(weighted, alpha * unweighted)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_scalar_alpha_is_uniform_weight_for_sequence_logits(loss_cls: type[torch.nn.Module]) -> None:
    logits = _seeded_logits(2, 5, 3)
    targets = _seeded_targets(3, 2, 5)

    weighted = loss_cls(alpha=0.25, reduction="none")(logits, targets)
    unweighted = loss_cls(alpha=None, reduction="none")(logits, targets)

    torch.testing.assert_close(weighted, 0.25 * unweighted)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("reduction", ["mean", "sum", "none"])
def test_zero_dim_tensor_alpha_behaves_like_python_scalar(loss_cls: type[torch.nn.Module], reduction: str) -> None:
    logits = _seeded_logits(6, 3)
    targets = torch.tensor([0, 1, 2, 2, 1, 0])

    from_tensor = loss_cls(alpha=torch.tensor(0.4), loss_type="multiclass", reduction=reduction)(logits, targets)
    from_float = loss_cls(alpha=0.4, loss_type="multiclass", reduction=reduction)(logits, targets)
    unweighted = loss_cls(alpha=None, loss_type="multiclass", reduction=reduction)(logits, targets)

    torch.testing.assert_close(from_tensor, from_float)
    torch.testing.assert_close(from_tensor, 0.4 * unweighted)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_docstring_says_scalar_alpha_is_same_weight_for_every_class(loss_cls: type[torch.nn.Module]) -> None:
    doc = ((loss_cls.__doc__ or "") + (loss_cls.__init__.__doc__ or "")).lower()

    assert "scalar" in doc
    assert "same weight" in doc or "every class" in doc or "all classes" in doc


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


# AC3: per-class alpha of the wrong length still raises


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("alpha_len", [2, 4])
def test_per_class_alpha_length_mismatch_raises(loss_cls: type[torch.nn.Module], alpha_len: int) -> None:
    loss_fn = loss_cls(alpha=torch.full((alpha_len,), 0.5), loss_type="multiclass")
    logits = _seeded_logits(4, 3)
    targets = torch.tensor([0, 1, 2, 0])

    with pytest.raises(
        ValueError,
        match=rf"Expected alpha to have 3 elements for multiclass loss, but got {alpha_len}\.",
    ):
        loss_fn(logits, targets)


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
def test_one_element_tensor_alpha_raises_unlike_zero_dim_scalar(loss_cls: type[torch.nn.Module]) -> None:
    logits = _seeded_logits(4, 3)
    targets = torch.tensor([0, 1, 2, 0])

    with pytest.raises(
        ValueError,
        match=r"Expected alpha to have 3 elements for multiclass loss, but got 1\.",
    ):
        loss_cls(alpha=torch.tensor([0.5]), loss_type="multiclass")(logits, targets)

    scalar_loss = loss_cls(alpha=torch.tensor(0.5), loss_type="multiclass")(logits, targets)
    assert torch.isfinite(scalar_loss)


# AC4: binary and multilabel results with the default alpha are unchanged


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

    loss = loss_cls(loss_type="binary")(logits, targets)

    torch.testing.assert_close(loss, _reference_sigmoid_focal(logits, targets))


@pytest.mark.parametrize("loss_cls", LOSS_CLASSES)
@pytest.mark.parametrize("shape", [(4, 3), (2, 5, 3)])
def test_default_alpha_multilabel_matches_reference(loss_cls: type[torch.nn.Module], shape: tuple[int, ...]) -> None:
    logits = _seeded_logits(*shape, seed=5)
    targets = _seeded_targets(2, *shape, seed=6).float()

    loss = loss_cls(loss_type="multilabel")(logits, targets)

    torch.testing.assert_close(loss, _reference_sigmoid_focal(logits, targets))


# AC5: gamma=0 and alpha=None reduces to cross entropy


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
