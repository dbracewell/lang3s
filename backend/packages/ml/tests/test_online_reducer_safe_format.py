"""Tests for story 038: ``OnlineReducer`` saves its PCA state as plain numpy arrays and loads it with
``allow_pickle=False``, so a tampered reducer file can't run code when it is loaded."""

import ast
import pickle
import tomllib
from pathlib import Path

import numpy as np
import pytest
from sklearn.decomposition import IncrementalPCA

from lang3s.ml.decomposition import online as online_module
from lang3s.ml.decomposition.online import OnlineReducer

ONLINE_PATH = Path(online_module.__file__).resolve()
ML_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
PACKAGES_DIR = Path(__file__).resolve().parents[2]

N_FEATURES = 10
N_COMPONENTS = 4

STATE_KEYS = {
    "components_",
    "mean_",
    "var_",
    "explained_variance_",
    "explained_variance_ratio_",
    "singular_values_",
    "noise_variance_",
    "n_samples_seen_",
    "n_components_",
    "n_features_in_",
}


class _SideEffect:
    """Unpickling this object creates ``marker`` (via the builtin ``open``), so a test can see whether it ran."""

    def __init__(self, marker: Path) -> None:
        self.marker = marker

    def __reduce__(self):
        return (open, (str(self.marker), "w"))


def _fitted_reducer(seed: int = 0) -> OnlineReducer:
    rng = np.random.default_rng(seed)
    reducer = OnlineReducer(reduced_dimensions=N_COMPONENTS)
    reducer.fit_batch(rng.standard_normal((20, N_FEATURES)))
    reducer.fit_batch(rng.standard_normal((20, N_FEATURES)))
    return reducer


def _probe(seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal((7, N_FEATURES))


# --- AC1: save writes plain arrays/numbers; load uses allow_pickle=False -----------------------------------------


def test_save_writes_npz_at_exact_path_readable_without_pickle(tmp_path: Path):
    """AC1: the saved file is an npz at exactly the given path, readable with allow_pickle=False."""
    path = tmp_path / "reducer.bin"
    _fitted_reducer().save(path)

    assert path.exists()
    assert not (tmp_path / "reducer.bin.npz").exists()
    with np.load(path, allow_pickle=False) as data:
        keys = set(data.files)
        assert STATE_KEYS <= keys, f"missing state keys: {STATE_KEYS - keys}"
        for key in keys:
            assert data[key].dtype != object, f"{key} is an object array"


def test_save_stores_settings_and_fitted_state(tmp_path: Path):
    """AC1: settings (n_components, whiten, batch_size) and fitted state are stored as plain values."""
    reducer = _fitted_reducer()
    path = tmp_path / "reducer.npz"
    reducer.save(path)

    with np.load(path, allow_pickle=False) as data:
        assert {"n_components", "whiten", "batch_size"} <= set(data.files)
        assert int(data["n_components"]) == N_COMPONENTS
        assert bool(data["whiten"]) is False
        np.testing.assert_allclose(np.asarray(data["components_"]), np.asarray(reducer.pca.components_, dtype=float))
        np.testing.assert_allclose(np.asarray(data["mean_"]), np.asarray(reducer.pca.mean_, dtype=float))
        assert int(data["n_samples_seen_"]) == 40
        assert int(data["n_features_in_"]) == N_FEATURES


def test_save_unfitted_reducer_raises(tmp_path: Path):
    """AC1 (edge): there is no state to save before fitting."""
    path = tmp_path / "reducer.npz"
    with pytest.raises(RuntimeError, match="PCA not fitted yet"):
        OnlineReducer(reduced_dimensions=N_COMPONENTS).save(path)
    assert not path.exists()


def test_load_passes_allow_pickle_false_to_numpy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """AC1: load reads the file through np.load with allow_pickle=False."""
    path = tmp_path / "reducer.npz"
    _fitted_reducer().save(path)

    calls: list[dict] = []
    real_load = np.load

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_load(*args, **kwargs)

    monkeypatch.setattr(online_module.np, "load", spy)
    OnlineReducer.load(path)

    assert calls, "np.load was not used"
    assert all(c.get("allow_pickle") is False for c in calls)


def test_online_source_has_no_joblib_or_pickle():
    """AC1: no joblib or pickle import/load remains in online.py, and it uses allow_pickle=False."""
    source = ONLINE_PATH.read_text()
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "joblib" not in imported
    assert "pickle" not in imported
    assert "joblib.load" not in source
    assert "pickle.load" not in source
    assert "allow_pickle=False" in source


# --- AC2: round trip --------------------------------------------------------------------------------------------


def test_round_trip_transform_matches(tmp_path: Path):
    """AC2: transform output after save/load matches the original within 1e-6."""
    reducer = _fitted_reducer()
    probe = _probe()
    before = reducer.transform(probe)

    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    assert loaded.fitted is True
    after = loaded.transform(probe)
    assert after.shape == (7, N_COMPONENTS)
    np.testing.assert_allclose(after, before, atol=1e-6)


def test_round_trip_uses_saved_n_components(tmp_path: Path):
    """AC2 (edge): a reducer with a non-default dimension keeps it after load."""
    rng = np.random.default_rng(3)
    reducer = OnlineReducer(reduced_dimensions=3)
    reducer.fit_batch(rng.standard_normal((15, N_FEATURES)))
    probe = _probe()

    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    assert loaded.pca.n_components == 3
    np.testing.assert_allclose(loaded.transform(probe), reducer.transform(probe), atol=1e-6)


def test_fit_batch_continues_after_load(tmp_path: Path):
    """AC2: a loaded reducer can keep partial fitting and matches one that never left memory."""
    reducer = _fitted_reducer()
    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    extra = np.random.default_rng(9).standard_normal((20, N_FEATURES))
    reducer.fit_batch(extra)
    loaded.fit_batch(extra)

    assert int(loaded.pca.n_samples_seen_) == 60
    probe = _probe()
    np.testing.assert_allclose(loaded.transform(probe), reducer.transform(probe), atol=1e-6)


def test_round_trip_preserves_whiten_and_batch_size(tmp_path: Path):
    """AC2: non-default whiten and batch_size settings survive save/load, and transform still matches."""
    rng = np.random.default_rng(5)
    reducer = OnlineReducer(reduced_dimensions=3)
    reducer.pca = IncrementalPCA(n_components=3, whiten=True, batch_size=25)
    reducer.fit_batch(rng.standard_normal((20, N_FEATURES)))
    reducer.fit_batch(rng.standard_normal((20, N_FEATURES)))
    probe = _probe()

    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    assert loaded.pca.whiten is True
    assert loaded.pca.batch_size == 25
    assert loaded.pca.n_components == 3
    np.testing.assert_allclose(loaded.transform(probe), reducer.transform(probe), atol=1e-6)


def test_round_trip_preserves_batch_size_fitted_by_fit(tmp_path: Path):
    """AC2: a PCA fitted with ``fit`` (which sets ``batch_size_``) keeps that value after save/load."""
    rng = np.random.default_rng(6)
    reducer = OnlineReducer(reduced_dimensions=N_COMPONENTS)
    reducer.pca.fit(rng.standard_normal((40, N_FEATURES)))
    reducer.fitted = True
    probe = _probe()

    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    assert loaded.pca.batch_size_ == reducer.pca.batch_size_
    np.testing.assert_allclose(loaded.transform(probe), reducer.transform(probe), atol=1e-6)


def test_round_trip_partial_fit_only_has_no_batch_size_attr(tmp_path: Path):
    """AC2 (edge): after partial_fit only, there is no ``batch_size_`` after load, and batch_size None stays None."""
    reducer = _fitted_reducer()
    assert reducer.pca.batch_size is None
    assert not hasattr(reducer.pca, "batch_size_")

    path = tmp_path / "reducer.npz"
    reducer.save(path)
    loaded = OnlineReducer.load(path)

    assert loaded.pca.batch_size is None
    assert not hasattr(loaded.pca, "batch_size_")


def test_load_missing_file_behaviour(tmp_path: Path):
    """AC2 (unchanged behaviour): missing file raises, or returns an unfitted reducer when throw_on_error=False."""
    missing = tmp_path / "nope.npz"
    with pytest.raises(FileNotFoundError):
        OnlineReducer.load(missing)
    reducer = OnlineReducer.load(missing, throw_on_error=False)
    assert reducer.fitted is False


# --- AC3: pickled content is rejected and never executed ---------------------------------------------------------


def test_load_raw_pickle_raises_and_runs_nothing(tmp_path: Path):
    """AC3: a raw pickle file (the old format, possibly tampered) raises and its payload never runs."""
    marker = tmp_path / "pwned"
    path = tmp_path / "topic_reducer.npz"
    with path.open("wb") as fh:
        pickle.dump(_SideEffect(marker), fh)

    with pytest.raises(ValueError):
        OnlineReducer.load(path)
    assert not marker.exists()


def test_load_npz_with_object_array_raises_and_runs_nothing(tmp_path: Path):
    """AC3: an npz holding a pickled object array raises and its payload never runs."""
    marker = tmp_path / "pwned"
    path = tmp_path / "reducer.npz"
    with path.open("wb") as fh:
        np.savez(fh, components_=np.array([_SideEffect(marker)], dtype=object))
    assert not marker.exists()

    with pytest.raises(ValueError):
        OnlineReducer.load(path)
    assert not marker.exists()


def _write_raw_pickle(path: Path, marker: Path) -> None:
    with path.open("wb") as fh:
        pickle.dump(_SideEffect(marker), fh)


def _write_npz_object_array(path: Path, marker: Path) -> None:
    with path.open("wb") as fh:
        np.savez(fh, components_=np.array([_SideEffect(marker)], dtype=object))


@pytest.mark.parametrize("writer", [_write_raw_pickle, _write_npz_object_array], ids=["raw_pickle", "npz_object"])
def test_load_pickled_content_raises_even_with_throw_on_error_false(tmp_path: Path, writer):
    """AC3: throw_on_error=False only covers a missing file; pickled content still raises ValueError, runs nothing."""
    marker = tmp_path / "pwned"
    path = tmp_path / "reducer.npz"
    writer(path, marker)

    with pytest.raises(ValueError):
        OnlineReducer.load(path, throw_on_error=False)
    assert not marker.exists()


def test_load_valid_npz_with_extra_object_array_raises_and_runs_nothing(tmp_path: Path):
    """AC3: a valid reducer npz with an extra pickled object array still raises and its payload never runs."""
    good = tmp_path / "good.npz"
    _fitted_reducer().save(good)
    with np.load(good, allow_pickle=False) as data:
        arrays = {name: data[name] for name in data.files}

    marker = tmp_path / "pwned"
    path = tmp_path / "reducer.npz"
    with path.open("wb") as fh:
        np.savez(fh, **arrays, evil=np.array([_SideEffect(marker)], dtype=object))
    assert not marker.exists()

    with pytest.raises(ValueError):
        OnlineReducer.load(path)
    assert not marker.exists()


def test_load_plain_npy_file_raises_value_error(tmp_path: Path):
    """AC3 (edge): a plain .npy array (not a reducer npz) is rejected with ValueError."""
    path = tmp_path / "reducer.npz"
    with path.open("wb") as fh:
        np.save(fh, np.arange(10, dtype=np.float64))

    with pytest.raises(ValueError):
        OnlineReducer.load(path)


# --- AC5: joblib dependency removed ------------------------------------------------------------------------------


def test_joblib_not_in_ml_dependencies():
    """AC5: lang3s-ml no longer declares joblib."""
    data = tomllib.loads(ML_PYPROJECT.read_text())
    deps = data["project"]["dependencies"]
    names = {
        d.split(";")[0].split("[")[0].split(">")[0].split("<")[0].split("=")[0].split("~")[0].strip() for d in deps
    }
    assert "joblib" not in {n.lower() for n in names}


def test_no_backend_source_imports_joblib():
    """AC5: nothing under backend/packages/*/src imports joblib (so dropping the dependency is safe)."""
    offenders = []
    for py in PACKAGES_DIR.glob("*/src/**/*.py"):
        tree = ast.parse(py.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "joblib" for a in node.names):
                offenders.append(str(py))
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "joblib":
                offenders.append(str(py))
    assert offenders == []
