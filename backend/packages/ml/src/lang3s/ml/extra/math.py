"""Vector mathematics, normalization, and geometric utilities.

Provides functions for array remapping, cosine similarity computation,
L2 vector normalization with epsilon stabilization, and weighted averaging.
"""

import numpy as np
from scipy.spatial.distance import cosine as scipy_cosine


def remap(
    value: float,
    old_min: float,
    old_max: float,
    new_min: float,
    new_max: float,
) -> float:
    """Linearly project a scalar value from an original interval to a new interval.

    Formula:
        $$v' = \text{new\_min} + \Delta v \times \text{scale}$$
        where $\Delta v = v - \text{old\_min}$ and
        $\text{scale} = \frac{\text{new\_max} - \text{new\_min}}{\text{old\_max} - \text{old\_min}}$.

    Guards against zero-division by returning `new_min` if `old_max == old_min`.

    Args:
        value: Input scalar to transform.
        old_min: Lower bound of the original range.
        old_max: Upper bound of the original range.
        new_min: Lower bound of the target range.
        new_max: Upper bound of the target range.

    Returns:
        The remapped scalar value within the target interval.
    """
    if old_max - old_min == 0:
        return new_min  # Avoid division by zero when source interval is degenerate
    return new_min + (value - old_min) * (new_max - new_min) / (old_max - old_min)


def cosine(
    n1: np.ndarray,
    n2: np.ndarray,
) -> float:
    """Compute the cosine similarity between two flattened arrays, clipped to [-1.0, 1.0].

    Flattens the inputs using `.ravel()` and evaluates:
        $$\text{similarity} = 1.0 - \text{cosine\_distance}(n_1, n_2)$$

    Args:
        n1: First input NumPy array or vector.
        n2: Second input NumPy array or vector.

    Returns:
        Cosine similarity scalar float bounded within [-1.0, 1.0].
    """
    v1 = n1.ravel()
    v2 = n2.ravel()
    if np.linalg.norm(v1) == 0 or np.linalg.norm(v2) == 0:
        return 0.0
    sim = 1.0 - scipy_cosine(v1, v2)
    return float(np.clip(sim, -1.0, 1.0))


def normalize(v: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    """Normalize vectors to unit length (L2 norm = 1.0) along their last axis.

    Adds a small epsilon to the Euclidean norm denominator to ensure numerical
    stability and prevent division by zero for zero-magnitude vectors:
        $$v_{\text{norm}} = \frac{v}{\|v\|_2 + \epsilon}$$

    Args:
        v: Input NumPy array of arbitrary shape with vectors along axis -1.
        eps: Small positive constant added to norm for numerical stability.

    Returns:
        L2-normalized NumPy array with identical shape to `v`.
    """
    norm = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / (norm + eps)


def weighted_average(
    *args: tuple[np.ndarray, float],
) -> np.ndarray:
    """Compute the elementwise weighted average across a sequence of (array, weight) pairs.

    If the total sum of weights equals zero, falls back to computing a direct
    weighted linear combination: $\sum (w_i \cdot \text{array}_i)$.

    Args:
        *args: Variable number of `(array, weight)` tuples.

    Returns:
        NumPy array representing the weighted average across axis 0.

    Raises:
        ValueError: If no arguments are provided.
    """
    if not args:
        raise ValueError("Must pass in at least one argument")

    arrays, weights = zip(*args)
    weight_sum = sum(weights)

    if weight_sum == 0:
        # Fall back to weighted sum when weights cancel out or sum to zero
        return sum(w * arr for arr, w in args)  # type: ignore

    return np.average(arrays, axis=0, weights=weights)
