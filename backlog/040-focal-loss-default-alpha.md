status: approved
approved_by: David Bracewell
approved_hash: c65d4fb5682058c2634e937e8cccd126f65e4a7d97fae64e62892079619d4f7e

# 040-focal-loss-default-alpha FocalLoss works with its default settings for multi-class problems
Depends on: none

## User story
As a Lang3s model trainer, I want `FocalLoss()` and `MaskedFocalLoss()` to work for a multi-class problem without setting `alpha` by hand so that the default settings don't raise an error.

## Acceptance criteria
- [ ] `FocalLoss()(logits, targets)` with logits of shape `(4, 3)` returns a finite scalar instead of raising `ValueError`. The same holds for `MaskedFocalLoss()`.
- [ ] A scalar `alpha` in multi-class mode applies the same weight to every class. The docstring says so.
- [ ] A per-class `alpha` tensor whose length doesn't match the number of classes still raises `ValueError` naming both lengths.
- [ ] Binary and multilabel results with the default `alpha` are unchanged.
- [ ] With `gamma=0` and `alpha=None`, multi-class focal loss equals `F.cross_entropy` to within 1e-6.
- [ ] Ml tests cover each criterion above.

## Out of scope
- Changing the default `gamma` or the reduction modes.
