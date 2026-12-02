"""Versions stamped on annotation sources by pipeline components that have no model metadata of their own."""

import functools
import importlib.metadata

PACKAGE_NAME = "lang3s-nlp"
"""The distribution whose installed version names the rule-based pipeline components."""


@functools.cache
def package_version() -> str:
    """Return the installed ``lang3s-nlp`` package version, for example ``"0.1.0"``."""
    return importlib.metadata.version(PACKAGE_NAME)
