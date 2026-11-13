"""Pydantic custom validators and serializers for NumPy array fields.

Provides `coerce_to_numpy` for transparent conversion of lists, vectors, or objects
implementing `.to_numpy()` into NumPy ndarrays, and the `NumpyArray` type annotation.
"""

from typing import Annotated, Any

import numpy as np
from pydantic import BeforeValidator, PlainSerializer


def coerce_to_numpy(v: Any) -> np.ndarray:
    """Coerce input data (lists, tuples, nested iterables, or custom objects) into a NumPy array.

    Args:
        v: Array-like object, existing `np.ndarray`, or object with a `.to_numpy()` method.

    Returns:
        A NumPy `ndarray` representation.

    Raises:
        ValueError: If `v` cannot be converted into a valid NumPy array.
    """
    if isinstance(v, np.ndarray):
        return v
    elif hasattr(v, "to_numpy"):
        return v.to_numpy()
    try:
        return np.asarray(v)
    except Exception as e:
        raise ValueError(f"Could not convert to numpy array: {e}")


# Pydantic field type that coerces input to np.ndarray on load and serializes to list[float] on dump
type NumpyArray = Annotated[
    np.ndarray,
    BeforeValidator(coerce_to_numpy),
    PlainSerializer(lambda x: x.tolist(), return_type=list[float], when_used="always"),
]
