import numpy as np
import pytest

from lang3s.ml.decomposition.online import OnlineReducer
from lang3s.ml.extra.math import cosine, normalize, remap, weighted_average


def test_remap():
    assert remap(5.0, 0.0, 10.0, 0.0, 100.0) == 50.0
    assert remap(0.0, 0.0, 10.0, 50.0, 100.0) == 50.0
    assert remap(10.0, 0.0, 10.0, 50.0, 100.0) == 100.0
    # Degenerate input range: old_max == old_min
    assert remap(5.0, 10.0, 10.0, 20.0, 30.0) == 20.0


def test_cosine():
    v1 = np.array([1.0, 0.0, 0.0])
    v2 = np.array([1.0, 0.0, 0.0])
    v3 = np.array([0.0, 1.0, 0.0])
    v4 = np.array([-1.0, 0.0, 0.0])

    assert pytest.approx(cosine(v1, v2), abs=1e-5) == 1.0
    assert pytest.approx(cosine(v1, v3), abs=1e-5) == 0.0
    assert pytest.approx(cosine(v1, v4), abs=1e-5) == -1.0


def test_normalize():
    v = np.array([3.0, 4.0])
    norm_v = normalize(v)
    assert pytest.approx(np.linalg.norm(norm_v), abs=1e-5) == 1.0
    assert pytest.approx(norm_v[0], abs=1e-5) == 0.6
    assert pytest.approx(norm_v[1], abs=1e-5) == 0.8

    # Zero vector does not divide by zero due to eps
    v_zero = np.zeros(5)
    norm_zero = normalize(v_zero)
    assert np.all(norm_zero == 0.0)


def test_weighted_average():
    v1 = np.array([1.0, 2.0])
    v2 = np.array([3.0, 4.0])
    avg = weighted_average((v1, 1.0), (v2, 3.0))
    # (1*[1,2] + 3*[3,4]) / 4 = [10/4, 14/4] = [2.5, 3.5]
    assert np.allclose(avg, np.array([2.5, 3.5]))

    # Empty args raises ValueError
    with pytest.raises(ValueError):
        weighted_average()


def test_online_reducer(tmp_path):
    reducer = OnlineReducer(reduced_dimensions=4)

    # Calling transform before fit raises RuntimeError
    with pytest.raises(RuntimeError, match="PCA not fitted yet"):
        reducer.transform(np.random.randn(5, 10))

    # Partial fit batch
    batch1 = np.random.randn(20, 10)
    reducer.fit_batch(batch1)
    batch2 = np.random.randn(20, 10)
    reducer.fit_batch(batch2)

    transformed = reducer.transform(batch1)
    assert transformed.shape == (20, 4)
    assert transformed.dtype == np.float32

    # Save and load roundtrip
    model_path = tmp_path / "reducer.joblib"
    reducer.save(model_path)
    loaded = OnlineReducer.load(model_path)
    assert loaded.fitted is True
    assert loaded.transform(batch1).shape == (20, 4)

    # Non-existent file error
    with pytest.raises(FileNotFoundError):
        OnlineReducer.load(tmp_path / "missing.joblib", throw_on_error=True)
