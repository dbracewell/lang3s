def normalize_text(text: str) -> str:
    import unicodedata

    """
    Normalizes a given text string by first performing NFKC normalization 
    and then converting it to lowercase and stripping
    leading and trailing whitespace.

    Args:
        text: The text string to normalize.

    Returns:
        The normalized text string.
    """
    return unicodedata.normalize("NFKC", text).lower().strip()


def normalize_url(url_string: str) -> str:
    from url_normalize import url_normalize  # pyright: ignore[reportUnknownVariableType]

    """
    Normalizes a given URL string using the url-normalize library.

    Args:
        url_string: The URL string to normalize.

    Returns:
        The normalized URL string, or None if the input is not a valid URL.
    """
    try:
        normalized = url_normalize(url_string)
        return normalized or url_string
    except Exception as e:
        print(f"Error normalizing URL: {e}")
    return url_string
