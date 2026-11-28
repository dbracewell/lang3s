"""Shared BeautifulSoup helpers for the HTML and Markdown text parsers."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bs4 import BeautifulSoup

# Elements whose contents are never visible page text and must not be extracted.
HIDDEN_TAGS = ("script", "style", "noscript", "template")


def drop_hidden_elements(soup: "BeautifulSoup") -> None:
    """Remove every `script`, `style`, `noscript`, and `template` element from `soup` in place."""
    for element in soup.find_all(HIDDEN_TAGS):
        element.decompose()
