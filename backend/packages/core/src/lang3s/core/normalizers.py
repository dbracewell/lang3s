"""Text and URL normalization utilities.

Provides functions to standardize text content (stripping HTML entities,
zero-width spaces, converting curved quotes to standard ASCII quotes,
Unicode NFC decomposition/composition, whitespace collapsing) and canonicalize URLs.
"""

import html
import re
import unicodedata

from lang3s.core import DEFAULT_LOGGER

# Mapping of various unicode quotation marks (curly, low-9, angle guillemets)
# to standard ASCII single and double quotes.
_quote_mapping: dict[str, str] = {
    "“": '"',  # Left double quotation mark
    "”": '"',  # Right double quotation mark
    "‘": "'",  # Left single quotation mark
    "’": "'",  # Right single quotation mark
    "„": '"',  # Double low-9 quotation mark (common in German, Polish, etc.)
    "‚": "'",  # Single low-9 quotation mark
    "«": '"',  # Left-pointing double angle quotation mark (guillemet)
    "»": '"',  # Right-pointing double angle quotation mark (guillemet)
    "‹": "'",  # Single left-pointing angle quotation mark
    "›": "'",  # Single right-pointing angle quotation mark
}

_quote_translation_table = str.maketrans(_quote_mapping)

# Regex pattern matching zero-width space (\u200b), zero-width non-joiner (\u200c),
# and zero-width joiner (\u200d) characters that frequently pollute scraped text.
_zero_width_pattern: re.Pattern[str] = re.compile(r"[\u200b\u200c\u200d]+")


def normalize_text(text: str, *, unescape_html: bool = True) -> str:
    """Normalize text by decoding HTML entities, stripping invisible chars, and standardizing quotes.

    Performs the following cleaning pipeline:
    1. Unescapes HTML entities (e.g. `&amp;` -> `&`, `&quot;` -> `"`) when `unescape_html` is True.
    2. Strips zero-width unicode characters (ZWSP, ZWNJ, ZWJ).
    3. Normalizes Unicode representations to NFC (Canonical Decomposition followed by Canonical Composition).
    4. Replaces curly/typographic single and double quotation marks with standard ASCII equivalents.
    5. Collapses all consecutive whitespace sequences (spaces, tabs, newlines) into single spaces and strips margins.

    Args:
        text: The raw input text string to normalize.
        unescape_html: Decode HTML entities. Pass False when the text was already decoded once
            (for example, BeautifulSoup `get_text()` output) so entities are not decoded twice.

    Returns:
        The normalized, sanitized single-line text string.
    """
    # 1. Unescape HTML entities
    if unescape_html:
        text = html.unescape(text)

    # 2. Strip invisible zero-width unicode characters
    text = _zero_width_pattern.sub("", text)

    # 3. Canonical Unicode normalization (NFC)
    text = unicodedata.normalize("NFC", text)

    # 4. Standardize quotes to ASCII equivalents
    normalized_text = text.translate(_quote_translation_table)

    # 5. Collapse multiple whitespace characters into single spaces and trim
    return " ".join(normalized_text.split())


def normalize_url(url_string: str) -> str:
    """Normalize and canonicalize a given URL string.

    Converts URLs to canonical form (lowercasing schemes and hosts, resolving
    relative path segments, standardizing port omissions, sorting query params
    where appropriate) using the `url-normalize` library.

    Args:
        url_string: The URL string to normalize.

    Returns:
        The normalized canonical URL, or the original string if normalization fails.
    """
    from url_normalize import url_normalize  # pyright: ignore[reportUnknownVariableType]

    try:
        normalized = url_normalize(url_string)
        return normalized or url_string
    except Exception as e:
        # Fallback to the original URL string if parsing/normalization raises an error
        DEFAULT_LOGGER.error(f"Error normalizing URL: {e}")
    return url_string
