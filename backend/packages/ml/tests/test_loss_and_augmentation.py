import pytest
import torch

from lang3s.ml.augmentation.mixup import Mixup
from lang3s.ml.loss.sequence import TransitionPenaltyLoss


def test_transition_penalty_loss_valid_and_invalid_transitions():
    idx2label = {
        0: "O",
        1: "B-PER",
        2: "I-PER",
        3: "B-LOC",
        4: "I-LOC",
    }
    loss_fn = TransitionPenaltyLoss(idx2label=idx2label, penalty=1.0)

    # Construct logits representing valid sequence: O -> B-PER -> I-PER -> O
    # Sequence length 4, batch size 1
    logits_valid = torch.full((1, 4, 5), -100.0)
    logits_valid[0, 0, 0] = 100.0  # O
    logits_valid[0, 1, 1] = 100.0  # B-PER
    logits_valid[0, 2, 2] = 100.0  # I-PER
    logits_valid[0, 3, 0] = 100.0  # O
    mask = torch.ones((1, 4), dtype=torch.bool)

    loss_valid = loss_fn(logits_valid, mask)
    assert pytest.approx(loss_valid.item(), abs=1e-4) == 0.0

    # Construct logits representing illegal transition: O -> I-PER
    logits_illegal = torch.full((1, 2, 5), -100.0)
    logits_illegal[0, 0, 0] = 100.0  # O
    logits_illegal[0, 1, 2] = 100.0  # I-PER
    mask2 = torch.ones((1, 2), dtype=torch.bool)

    loss_illegal = loss_fn(logits_illegal, mask2)
    assert loss_illegal.item() > 0.9  # Should receive heavy transition penalty


def test_mixup_augmentation():
    mixup = Mixup(alpha=0.5)
    x = torch.randn(10, 16)
    y = torch.randint(0, 3, (10,))

    mixed_x, y_a, y_b, lam = mixup.augment(x, y)
    assert mixed_x.shape == x.shape
    assert y_a.shape == y.shape
    assert y_b.shape == y.shape
    assert 0.0 <= lam <= 1.0

    # Test disabled mixup (alpha <= 0)
    mixup_disabled = Mixup(alpha=0.0)
    mixed_x, _, _, lam = mixup_disabled.augment(x, y)
    assert lam == 1.0
    assert torch.allclose(mixed_x, x)
