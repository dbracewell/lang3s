status: approved
approved_by: David Bracewell
approved_hash: e5fa5da1acbd0c17bbac2b294d8df64e13563a1760cc7cea9ccaed7ebd97e088

# 041-dora-identity-init DoRA activation adapters leave the frozen model unchanged at the start of training
Depends on: none

## User story
As a Lang3s model trainer, I want a freshly created DoRA activation adapter to pass its input through unchanged, like the LoRA adapter does, so that training starts from the frozen model's real representations.

## Acceptance criteria
- [ ] A new `DoRAActivationAdapter` returns its input unchanged to within 1e-5 for inputs with norms between 0.1 and 100.
- [ ] A new parallel adapter that combines LoRA and DoRA (`ml/layer/adapter.py`, around line 255) also returns its input unchanged to within 1e-5.
- [ ] After one optimizer step on a non-zero loss, the adapter output differs from its input.
- [ ] A zero input row returns zeros, not NaN, in float32 and float16.
- [ ] The existing LoRA adapter results are unchanged.
- [ ] Ml tests cover each criterion above.

## Out of scope
- Changing the weight-based DoRA layer, which already behaves this way.
- Retraining existing adapters.
