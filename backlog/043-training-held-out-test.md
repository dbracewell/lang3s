status: approved
approved_by: David Bracewell
approved_hash: 07c0f964bb468bf57960470112e058ee7d030cb1ffab1e5c79c0b5a61d623024

# 043-training-held-out-test Training reports final scores on data it never used to pick the model
Depends on: none

## User story
As a Lang3s model trainer, I want the final scores reported after training to come from a test split that early stopping and checkpoint choice never saw so that the scores honestly show how the model will do on new data.

## Acceptance criteria
- [ ] The trainer in `nlp/training/trainer.py` takes an optional test dataloader. When one is given, the final evaluation after loading the best checkpoint runs on it, not on the validation dataloader.
- [ ] `iob.py` and `sentenceclf.py` split the data into train, validation and test with a fixed seed, with the test share configurable (default 10%), and no example appears in more than one split.
- [ ] When no test split is available, the final results are labelled "validation" in the printed output and the saved file, never "test".
- [ ] Nlp tests cover each criterion above with a tiny fake model and dataset.

## Out of scope
- Cross-validation.
- Changing model architectures or hyperparameters.
