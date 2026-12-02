"""Annotation ``source`` values of the form ``component@version``.

A pipeline component stamps each annotation it creates with its component name and the version of the model (or of
the ``lang3s-nlp`` package) that produced it. Annotations stored before this format keep their bare component name.
"""

SOURCE_SEPARATOR = "@"
"""Separator between the component and the version in an annotation ``source``."""


def format_source(component: str, version: str) -> str:
    """Return the annotation source ``component@version``.

    Args:
        component: The pipeline component, for example ``"ner"``.
        version: The model name and version, or the package version, for example ``"en_core_web_trf-3.8.0"``.

    Raises:
        ValueError: If ``component`` or ``version`` is empty, or either part contains ``@``, so the result would not
            have exactly one ``@``.
    """
    if not component or not version:
        raise ValueError("annotation source component and version must not be empty")
    if SOURCE_SEPARATOR in component or SOURCE_SEPARATOR in version:
        raise ValueError(f"annotation source parts must not contain {SOURCE_SEPARATOR!r}")
    return f"{component}{SOURCE_SEPARATOR}{version}"


def source_component(source: str) -> str:
    """Return the component of an annotation ``source``: the part before the first ``@``.

    A legacy source without ``@`` (for example ``"ner"``) is returned unchanged.
    """
    return source.split(SOURCE_SEPARATOR, 1)[0]
