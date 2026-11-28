from pathlib import Path

import numpy as np
from numpy.lib.npyio import NpzFile
from sklearn.decomposition import IncrementalPCA

# Fitted IncrementalPCA attributes stored as float arrays.
_FLOAT_STATE = (
    "components_",
    "mean_",
    "var_",
    "explained_variance_",
    "explained_variance_ratio_",
    "singular_values_",
    "noise_variance_",
)
# Fitted IncrementalPCA attributes stored as integers.
_INT_STATE = ("n_samples_seen_", "n_components_", "n_features_in_")
# Set by ``IncrementalPCA.fit`` but not ``partial_fit``; stored as -1 when absent.
_OPTIONAL_INT_STATE = ("batch_size_",)


class OnlineReducer:
    """Incremental PCA reducer that saves its state as plain numpy arrays, never as a pickle."""

    def __init__(self, reduced_dimensions: int = 64):
        self.pca = IncrementalPCA(n_components=reduced_dimensions)
        self.fitted = False

    def fit_batch(self, batch):
        self.pca.partial_fit(batch)
        self.fitted = True

    def transform(self, vectors):
        if not self.fitted:
            raise RuntimeError("PCA not fitted yet.")
        return self.pca.transform(vectors).astype(np.float32)

    def save(self, model_file: str | Path):
        """Write the PCA settings and fitted state to an npz file at exactly ``model_file``."""
        if not self.fitted:
            raise RuntimeError("PCA not fitted yet.")
        pca = self.pca
        batch_size = pca.batch_size
        state: dict[str, np.ndarray] = {
            "n_components": np.asarray(-1 if pca.n_components is None else int(pca.n_components), dtype=np.int64),
            "whiten": np.asarray(bool(pca.whiten), dtype=np.bool_),
            # -1 encodes batch_size=None (sklearn then uses 5 * n_features).
            "batch_size": np.asarray(-1 if batch_size is None else int(batch_size), dtype=np.int64),
        }
        for name in _FLOAT_STATE:
            state[name] = np.asarray(getattr(pca, name), dtype=np.float64)
        for name in _INT_STATE:
            state[name] = np.asarray(int(getattr(pca, name)), dtype=np.int64)
        for name in _OPTIONAL_INT_STATE:
            value = getattr(pca, name, None)
            state[name] = np.asarray(-1 if value is None else int(value), dtype=np.int64)
        with Path(model_file).open("wb") as fh:
            np.savez(fh, **state)

    @staticmethod
    def load(model_file: str | Path, throw_on_error: bool = True):
        """Load a reducer saved by ``save``; pickled content is rejected (``allow_pickle=False``).

        A missing file raises ``FileNotFoundError``, or returns an unfitted reducer when ``throw_on_error`` is False.
        """
        reducer = OnlineReducer()
        if not Path(model_file).exists():
            if throw_on_error:
                raise FileNotFoundError(model_file)
            return reducer
        loaded = np.load(model_file, allow_pickle=False)
        if not isinstance(loaded, NpzFile):
            raise ValueError(f"{model_file} is not a saved OnlineReducer (.npz archive)")
        with loaded as npz:
            # Reading every array up front makes any pickled (object) array raise ValueError right away.
            data = {name: npz[name] for name in npz.files}
        n_components = int(data["n_components"])
        batch_size = int(data["batch_size"])
        pca = IncrementalPCA(
            n_components=None if n_components < 0 else n_components,
            whiten=bool(data["whiten"]),
            batch_size=None if batch_size < 0 else batch_size,
        )
        for name in _FLOAT_STATE:
            value = np.asarray(data[name], dtype=np.float64)
            setattr(pca, name, value if value.ndim else float(value))
        for name in _INT_STATE:
            setattr(pca, name, int(data[name]))
        for name in _OPTIONAL_INT_STATE:
            value = int(data[name])
            if value >= 0:
                setattr(pca, name, value)
        reducer.pca = pca
        reducer.fitted = True
        return reducer
