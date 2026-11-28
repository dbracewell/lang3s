"""Story 037: HTML and Markdown text extraction.

Covers single entity decoding for HTML/Markdown, removal of non-visible elements,
protection of parser-owned metadata keys from `<meta>` tags, and unchanged plain
text decoding.
"""

import inspect

import pytest

from lang3s.core.io.parser.text.html_parser import html_parser
from lang3s.core.io.parser.text.markdown_parser import markdown_parser
from lang3s.core.io.parser.text.plain_text_parser import plain_text_parser
from lang3s.core.normalizers import normalize_text

HIDDEN_ELEMENTS = [
    ("script", "<script>var secret=1;</script>", "secret"),
    ("style", "<style>body { color: red; }</style>", "color"),
    ("noscript", "<noscript>noscript text</noscript>", "noscript text"),
    ("template", "<template><p>tpl text</p></template>", "tpl text"),
]


# AC1: HTML entities are decoded exactly once (HTML parser)


def test_html_parser_decodes_escaped_script_tag_once():
    result = html_parser("<html><body><p>&amp;lt;script&amp;gt;</p></body></html>")
    assert result.content == "&lt;script&gt;"
    assert "<script" not in result.content


def test_html_parser_decodes_mixed_entities_exactly_once():
    result = html_parser("<p>Tom &amp;amp; Jerry &amp; friends</p>")
    assert result.content == "Tom &amp; Jerry & friends"


# AC1: HTML entities are decoded exactly once (Markdown parser)


def test_markdown_parser_decodes_escaped_script_tag_once():
    # Python-Markdown emits `<p>&amp;lt;script&amp;gt;</p>`; BeautifulSoup decodes that once.
    result = markdown_parser("&amp;lt;script&amp;gt;")
    assert result.content == "&lt;script&gt;"
    assert "<script" not in result.content


def test_markdown_parser_decodes_escaped_script_tag_in_paragraph_once():
    result = markdown_parser("Some prose.\n\n&amp;lt;script&amp;gt; is escaped.")
    assert result.content == "Some prose. &lt;script&gt; is escaped."
    assert "<script" not in result.content


# AC2: script, style, noscript and template contents are not extracted (HTML parser)


@pytest.mark.parametrize(("tag", "markup", "hidden"), HIDDEN_ELEMENTS, ids=[t for t, _, _ in HIDDEN_ELEMENTS])
def test_html_parser_drops_hidden_element_body_contents(tag, markup, hidden):
    result = html_parser(f"<html><body><p>before</p>{markup}<p>after</p></body></html>")
    assert hidden not in result.content
    assert "before" in result.content
    assert "after" in result.content


@pytest.mark.parametrize(("tag", "markup", "hidden"), HIDDEN_ELEMENTS, ids=[t for t, _, _ in HIDDEN_ELEMENTS])
def test_html_parser_drops_hidden_element_head_contents(tag, markup, hidden):
    result = html_parser(f"<html><head>{markup}</head><body><p>visible body</p></body></html>")
    assert hidden not in result.content
    assert result.content == "visible body"


# AC2: script, style, noscript and template contents are not extracted (Markdown parser)


@pytest.mark.parametrize(("tag", "markup", "hidden"), HIDDEN_ELEMENTS, ids=[t for t, _, _ in HIDDEN_ELEMENTS])
def test_markdown_parser_drops_hidden_raw_html_block(tag, markup, hidden):
    result = markdown_parser(f"before prose\n\n{markup}\n\nafter prose")
    assert hidden not in result.content
    assert "before prose" in result.content
    assert "after prose" in result.content


@pytest.mark.parametrize(("tag", "markup", "hidden"), HIDDEN_ELEMENTS, ids=[t for t, _, _ in HIDDEN_ELEMENTS])
def test_markdown_parser_drops_hidden_inline_raw_html(tag, markup, hidden):
    result = markdown_parser(f"before {markup} after")
    assert hidden not in result.content
    assert "before" in result.content
    assert "after" in result.content


# AC3: meta tags named title or urls never overwrite parser-owned metadata


def test_html_parser_meta_title_and_urls_do_not_overwrite_extracted_values():
    result = html_parser(
        "<html><head><title>Real</title>"
        '<meta name="title" content="Fake">'
        '<meta property="urls" content="https://evil.example">'
        '<meta name="description" content="A page">'
        '<meta property="og:title" content="OG Title">'
        '</head><body><a href="https://a.example">x</a></body></html>'
    )
    assert result.metadata["title"] == "Real"
    assert result.metadata["urls"] == ["https://a.example"]
    assert result.metadata["description"] == "A page"
    assert result.metadata["og:title"] == "OG Title"


def test_html_parser_meta_title_and_urls_overwrite_is_case_insensitive():
    result = html_parser(
        "<html><head><title>Real</title>"
        '<meta name="TITLE" content="Fake">'
        '<meta property="URLs" content="https://evil.example">'
        '</head><body><a href="https://a.example">x</a></body></html>'
    )
    assert result.metadata["title"] == "Real"
    assert result.metadata["urls"] == ["https://a.example"]
    assert "Fake" not in result.metadata.values()
    assert "https://evil.example" not in result.metadata.values()


def test_html_parser_meta_title_and_urls_skipped_when_parser_finds_none():
    result = html_parser(
        "<html><head>"
        '<meta name="title" content="Fake">'
        '<meta name="urls" content="https://evil.example">'
        '<meta name="Title" content="Fake2">'
        '<meta name="description" content="A page">'
        "</head><body><p>No links here</p></body></html>"
    )
    assert "title" not in result.metadata
    assert "urls" not in result.metadata
    assert all(key.lower() not in {"title", "urls"} for key in result.metadata)
    assert result.metadata == {"description": "A page"}


# AC4: plain text parsing still decodes HTML entities once


def test_plain_text_parser_still_decodes_entities_once():
    result = plain_text_parser("&amp;lt;b&amp;gt; &amp; x")
    assert result.content == "&lt;b&gt; & x"


def test_normalize_text_default_still_unescapes_once():
    assert normalize_text("&amp;lt;b&amp;gt; &amp; x") == "&lt;b&gt; & x"


def test_normalize_text_accepts_keyword_only_unescape_html_flag():
    parameter = inspect.signature(normalize_text).parameters.get("unescape_html")
    assert parameter is not None, "normalize_text must accept an unescape_html keyword"
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is True


def test_normalize_text_without_unescape_leaves_entities_alone():
    parameter = inspect.signature(normalize_text).parameters.get("unescape_html")
    assert parameter is not None, "normalize_text must accept an unescape_html keyword"
    assert normalize_text("  &lt;b&gt;  &amp; x ", unescape_html=False) == "&lt;b&gt; &amp; x"


# AC2: multi-line template blocks in Markdown are not extracted


@pytest.mark.parametrize(
    "template_block",
    [
        '<template>\n<p>tpl <a href="https://tpl.example">l</a></p>\n</template>',
        '<template>\n<p>tpl <a href="https://tpl.example">l</a></p>\n\n<p>tpl again</p>\n</template>',
    ],
    ids=["multi_line", "blank_line_inside"],
)
def test_markdown_parser_drops_multi_line_template_block(template_block):
    result = markdown_parser(f"before\n\n{template_block}\n\nafter")
    assert "tpl" not in result.content
    assert "before" in result.content
    assert "after" in result.content
    assert "https://tpl.example" not in result.metadata.get("urls", [])


# AC2: links and titles inside hidden elements are not collected (HTML parser)

HIDDEN_LINK_WRAPPERS = ["template", "noscript"]


@pytest.mark.parametrize("tag", HIDDEN_LINK_WRAPPERS)
def test_html_parser_ignores_links_inside_hidden_elements(tag):
    result = html_parser(
        "<html><body>"
        f'<{tag}><a href="https://hidden.example">x</a></{tag}>'
        '<p><a href="https://visible.example">y</a></p>'
        "</body></html>"
    )
    urls = result.metadata.get("urls", [])
    assert "https://hidden.example" not in urls
    assert "https://visible.example" in urls


def test_html_parser_ignores_title_inside_template_when_real_title_exists():
    result = html_parser(
        "<html><head><title>Real</title></head><body><template><title>Fake</title></template><p>body</p></body></html>"
    )
    assert result.metadata.get("title") == "Real"
    assert "Fake" not in result.content


def test_html_parser_ignores_title_inside_template_when_no_real_title():
    result = html_parser("<html><body><template><title>Fake</title></template><p>body</p></body></html>")
    assert result.metadata.get("title") != "Fake"
    assert "Fake" not in result.content


# AC2: links inside hidden raw HTML are not collected (Markdown parser)


@pytest.mark.parametrize(
    "markup",
    [
        '<noscript><a href="https://hidden.example">x</a></noscript>',
        '<template><a href="https://hidden.example">x</a></template>',
    ],
    ids=["noscript", "template"],
)
def test_markdown_parser_ignores_links_inside_hidden_raw_html(markup):
    result = markdown_parser(f"before\n\n{markup}\n\n[visible](https://visible.example) after")
    urls = result.metadata.get("urls", [])
    assert "https://hidden.example" not in urls
    assert "https://visible.example" in urls
    assert "before" in result.content
    assert "after" in result.content


# AC2: nested hidden elements are removed without error


def test_html_parser_drops_nested_hidden_elements():
    result = html_parser("<body><p>keep</p><template><script>var x=1;</script><p>tpl</p></template></body>")
    assert "keep" in result.content
    assert "var x" not in result.content
    assert "tpl" not in result.content
