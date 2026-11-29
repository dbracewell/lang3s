import pytest
import torch

from lang3s.ml.loss.focal import FocalLoss, MaskedFocalLoss


def test_focal_loss_multiclass_valid_alpha():
    num_classes = 4
    weights = torch.tensor([0.1, 0.4, 0.3, 0.2])
    loss_fn = FocalLoss(alpha=weights, loss_type="multiclass", reduction="mean")

    logits = torch.randn(8, num_classes)
    targets = torch.tensor([0, 1, 2, 3, 0, 1, 2, 3])

    loss = loss_fn(logits, targets)
    assert loss.ndim == 0
    assert not torch.isnan(loss)
    assert loss.item() > 0


def test_focal_loss_multiclass_alpha_device_transfer():
    num_classes = 3
    # Initialize alpha on CPU
    weights = torch.tensor([0.2, 0.5, 0.3], device="cpu")
    loss_fn = FocalLoss(alpha=weights, loss_type="multiclass")

    # If CUDA / MPS is available, test with target device; otherwise use CPU
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    logits = torch.randn(4, num_classes, device=device)
    targets = torch.tensor([0, 1, 2, 0], device=device)

    loss = loss_fn(logits, targets)
    assert loss.device.type == device
    assert not torch.isnan(loss)


def test_focal_loss_multiclass_mismatched_alpha_raises_value_error():
    num_classes = 4
    # Per-class alpha tensor with the wrong number of entries
    loss_fn = FocalLoss(alpha=torch.tensor([0.5, 0.5]), loss_type="multiclass")

    logits = torch.randn(4, num_classes)
    targets = torch.tensor([0, 1, 2, 3])

    with pytest.raises(ValueError, match=r"Expected alpha to have 4 elements for multiclass loss, but got 2"):
        loss_fn(logits, targets)


def test_focal_loss_multiclass_none_alpha():
    num_classes = 3
    loss_fn = FocalLoss(alpha=None, loss_type="multiclass")
    logits = torch.randn(4, num_classes)
    targets = torch.tensor([0, 1, 2, 0])
    loss = loss_fn(logits, targets)
    assert not torch.isnan(loss)
    assert loss.item() > 0


def test_masked_focal_loss_multiclass():
    num_classes = 3
    weights = torch.tensor([0.3, 0.3, 0.4])
    loss_fn = MaskedFocalLoss(alpha=weights, loss_type="multiclass", ignore_index=-100)

    logits = torch.randn(4, num_classes)
    targets = torch.tensor([0, -100, 2, 1])

    loss = loss_fn(logits, targets)
    assert not torch.isnan(loss)
    assert loss.item() > 0


def test_masked_focal_loss_multiclass_mismatched_alpha():
    num_classes = 3
    loss_fn = MaskedFocalLoss(alpha=torch.tensor([0.5, 0.5]), loss_type="multiclass")
    logits = torch.randn(4, num_classes)
    targets = torch.tensor([0, 1, 2, 0])

    with pytest.raises(ValueError, match=r"Expected alpha to have 3 elements for multiclass loss, but got 2"):
        loss_fn(logits, targets)


def test_focal_loss_binary_and_multilabel():
    loss_bce = FocalLoss(alpha=0.25, loss_type="binary")
    logits = torch.randn(4)
    targets = torch.tensor([1.0, 0.0, 1.0, 0.0])
    loss = loss_bce(logits, targets)
    assert not torch.isnan(loss)
    assert loss.item() > 0

    loss_ml = FocalLoss(alpha=0.25, loss_type="multilabel")
    logits_ml = torch.randn(4, 3)
    targets_ml = torch.tensor([[1.0, 0.0, 1.0], [0.0, 1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
    loss_multi = loss_ml(logits_ml, targets_ml)
    assert not torch.isnan(loss_multi)
    assert loss_multi.item() > 0


def test_focal_loss_3d_sequence_logits():
    logits = torch.randn(2, 5, 3, requires_grad=True)
    targets_mc = torch.randint(0, 3, (2, 5))
    loss_mc = FocalLoss(alpha=torch.tensor([0.2, 0.3, 0.5]), loss_type="multiclass")(logits, targets_mc)
    assert loss_mc.ndim == 0 and not torch.isnan(loss_mc)

    targets_ml = torch.randint(0, 2, (2, 5, 3)).float()
    loss_ml = FocalLoss(alpha=torch.tensor([0.2, 0.3, 0.5]), loss_type="multilabel")(logits, targets_ml)
    assert loss_ml.ndim == 0 and not torch.isnan(loss_ml)


def test_masked_focal_loss_multilabel_custom_ignore_and_all_masked_backward():
    loss_fn = MaskedFocalLoss(alpha=torch.tensor([0.2, 0.8]), loss_type="multilabel", ignore_index=-1)
    logits = torch.randn(3, 2, requires_grad=True)
    targets = torch.tensor([[1.0, -1.0], [-1.0, 0.0], [0.0, 1.0]])
    loss = loss_fn(logits, targets)
    assert not torch.isnan(loss)
    loss.backward()

    # All-masked batch should still allow backward()
    logits2 = torch.randn(2, 3, requires_grad=True)
    targets2 = torch.full((2,), -100, dtype=torch.long)
    loss2 = MaskedFocalLoss(alpha=None, loss_type="multiclass", ignore_index=-100)(logits2, targets2)
    assert loss2.item() == 0.0
    loss2.backward()
