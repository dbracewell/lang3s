status: approved
approved_by: David Bracewell
approved_hash: c8b8b16f26ddee78967fca5fe5ab086207c5bf626fbb7846187cc2460246d442

# 038-topic-reducer-safe-format The topic reducer is saved and loaded without pickle
Depends on: none

## User story
As a Lang3s operator, I want the topic model's reducer to be stored in a format that can't run code when loaded so that a tampered file in the models folder can't execute anything when the API starts.

## Acceptance criteria
- [ ] `OnlineReducer.save` writes the PCA state as plain arrays and numbers (for example `np.savez`), and `OnlineReducer.load` reads it with `allow_pickle=False`. No `joblib` or `pickle` load remains in `ml/decomposition/online.py`.
- [ ] A reducer saved and loaded again gives the same `transform` output as before saving, to within 1e-6.
- [ ] `load` of a file that contains a pickled object raises an error and runs nothing.
- [ ] If only an old `topic_reducer.pkl` exists, `Lang3sTopicModel()` logs a warning naming the file and starts with an unfitted reducer instead of loading it.
- [ ] `joblib` is removed from `lang3s-ml`'s dependencies if nothing else imports it.
- [ ] Ml and nlp tests cover each criterion above.

## Out of scope
- Converting existing `.pkl` files automatically.
- Other model files.
