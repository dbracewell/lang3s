# pyright: reportPrivateUsage=false
"""Tests for story 038: ``Lang3sTopicModel()`` loads its reducer from ``topic_reducer.npz`` and never loads an old
pickled ``topic_reducer.pkl``; it warns about the old file and starts with an unfitted reducer instead. No models are
loaded (``config.root_dir`` points at a tmp dir)."""

import pickle
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from lang3s.core import config
from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.nlp.pipeline.topic import model as model_module
from lang3s.nlp.pipeline.topic.model import Lang3sTopicModel

DIM = 4
N_FEATURES = 10


class _SideEffect:
    """Unpickling this object creates ``marker`` (via the builtin ``open``), so a test can see whether it ran."""

    def __init__(self, marker: Path) -> None:
        self.marker = marker

    def __reduce__(self):
        return (open, (str(self.marker), "w"))


@pytest.fixture
def models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(config, "root_dir", tmp_path)
    monkeypatch.setattr(config, "topic_model_reduced_dimension", DIM)
    path = config.models_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def logger(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock()
    monkeypatch.setattr(model_module, "logger", mock)
    return mock


@pytest.fixture
def load_spy(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []
    real_load = OnlineReducer.load

    def spy(model_file, throw_on_error: bool = True):
        calls.append(Path(model_file))
        return real_load(model_file, throw_on_error=throw_on_error)

    monkeypatch.setattr(OnlineReducer, "load", staticmethod(spy))
    return calls


def _write_malicious_pkl(models_dir: Path, marker: Path) -> Path:
    pkl = models_dir / "topic_reducer.pkl"
    with pkl.open("wb") as fh:
        pickle.dump(_SideEffect(marker), fh)
    return pkl


def _fitted_reducer() -> OnlineReducer:
    rng = np.random.default_rng(0)
    reducer = OnlineReducer(reduced_dimensions=DIM)
    reducer.fit_batch(rng.standard_normal((20, N_FEATURES)))
    return reducer


def _logged_text(mock_method: MagicMock) -> str:
    return " ".join(str(a) for call in mock_method.call_args_list for a in (*call.args, *call.kwargs.values()))


def test_only_pkl_warns_and_starts_unfitted(models_dir: Path, tmp_path: Path, logger: MagicMock, load_spy: list[Path]):
    """AC4: only an old pkl exists -> warning naming the file, unfitted reducer, pkl never unpickled or loaded."""
    marker = tmp_path / "pwned"
    pkl = _write_malicious_pkl(models_dir, marker)

    model = Lang3sTopicModel()

    assert not marker.exists(), "the old pickle was unpickled"
    assert pkl not in load_spy, "OnlineReducer.load was called on the pkl"
    assert model._reducer.fitted is False
    assert model._reducer.pca.n_components == DIM
    assert logger.warning.called
    assert "topic_reducer.pkl" in _logged_text(logger.warning)


def test_npz_is_loaded_fitted(models_dir: Path, logger: MagicMock, load_spy: list[Path]):
    """AC4 (happy path): a topic_reducer.npz is loaded and the reducer starts fitted, with the same transform."""
    reducer = _fitted_reducer()
    npz = models_dir / "topic_reducer.npz"
    reducer.save(npz)

    model = Lang3sTopicModel()

    assert npz in load_spy
    assert model._reducer.fitted is True
    probe = np.random.default_rng(1).standard_normal((3, N_FEATURES))
    np.testing.assert_allclose(model._reducer.transform(probe), reducer.transform(probe), atol=1e-6)
    assert "topic_reducer.pkl" not in _logged_text(logger.warning)


def test_npz_preferred_over_pkl_and_pkl_not_unpickled(
    models_dir: Path, tmp_path: Path, logger: MagicMock, load_spy: list[Path]
):
    """AC4 (edge): with both files, the npz is used and the pkl is never unpickled."""
    marker = tmp_path / "pwned"
    pkl = _write_malicious_pkl(models_dir, marker)
    _fitted_reducer().save(models_dir / "topic_reducer.npz")

    model = Lang3sTopicModel()

    assert not marker.exists()
    assert pkl not in load_spy
    assert model._reducer.fitted is True


def test_no_reducer_file_starts_unfitted_without_warning(models_dir: Path, logger: MagicMock, load_spy: list[Path]):
    """AC4 (edge): with neither file, the reducer is unfitted and nothing is logged as a warning."""
    model = Lang3sTopicModel()

    assert model._reducer.fitted is False
    assert model._reducer.pca.n_components == DIM
    assert not logger.warning.called
    assert load_spy == []


def _write_npz_object_array(path: Path, marker: Path) -> None:
    with path.open("wb") as fh:
        np.savez(fh, components_=np.array([_SideEffect(marker)], dtype=object))


def _write_raw_pickle(path: Path, marker: Path) -> None:
    with path.open("wb") as fh:
        pickle.dump(_SideEffect(marker), fh)


@pytest.mark.parametrize("writer", [_write_npz_object_array, _write_raw_pickle], ids=["npz_object", "raw_pickle"])
def test_tampered_npz_raises_and_runs_nothing(models_dir: Path, tmp_path: Path, logger: MagicMock, writer):
    """AC3/AC4: a tampered topic_reducer.npz makes Lang3sTopicModel() raise ValueError; its payload never runs."""
    marker = tmp_path / "pwned"
    writer(models_dir / "topic_reducer.npz", marker)

    with pytest.raises(ValueError):
        Lang3sTopicModel()
    assert not marker.exists()
