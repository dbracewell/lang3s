import html
import re
import unicodedata

_quote_mapping = {
    "“": '"',  # Left double quotation mark
    "”": '"',  # Right double quotation mark
    "‘": "'",  # Left single quotation mark
    "’": "'",  # Right single quotation mark
    "„": '"',  # Double low-9 quotation mark (used in some languages)
    "‚": "'",  # Single low-9 quotation mark
    "«": '"',  # Left-pointing double angle quotation mark
    "»": '"',  # Right-pointing double angle quotation mark
    "‹": "'",  # Single left-pointing angle quotation mark
    "›": "'",  # Single right-pointing angle quotation mark
}

_zero_width_pattern = re.compile(r"[\u200b\u200c\u200d]+")


def normalize_text(text: str) -> str:
    """
    Normalizes a given text string by first performing NFKC normalization
    and then converting it to lowercase and stripping
    leading and trailing whitespace.

    Args:
        text: The text string to normalize.

    Returns:
        The normalized text string.
    """
    text = html.unescape(text)
    text = _zero_width_pattern.sub("", text)
    text = unicodedata.normalize("NFC", text)
    normalized_text = ""
    for char in text:
        normalized_text += _quote_mapping.get(char, char)
    return " ".join(normalized_text.split())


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
