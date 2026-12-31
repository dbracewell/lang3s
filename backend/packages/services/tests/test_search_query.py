"""Story 204-sentence-search-api: the query syntax of ``GET /search/sentences`` (criteria 2, 3 and 9)."""

import pytest

from lang3s.services.domain.search.query import SearchQueryError, parse_query


@pytest.mark.parametrize(
    ("q", "pgroonga"),
    [
        # The syntax table of the story.
        ("tax budget", '"tax" "budget"'),
        ("tax AND budget", '"tax" "budget"'),
        ("tax OR budget", '"tax" OR "budget"'),
        ("minister NOT tax", '"minister" -"tax"'),
        ('"prime minister"', '"prime minister"'),
        ("minister (tax OR budget)", '"minister" ("tax" OR "budget")'),
        # NOT binds tightest, then AND, then OR.
        ("tax OR budget cut", '"tax" OR ("budget" "cut")'),
        ("tax AND budget OR cut", '("tax" "budget") OR "cut"'),
        ("tax OR cut NOT war", '"tax" OR ("cut" -"war")'),
        ("minister NOT tax budget", '"minister" "budget" -"tax"'),
        ("(tax OR budget) cut", '("tax" OR "budget") "cut"'),
        ("(minister NOT tax) OR budget", '("minister" -"tax") OR "budget"'),
        ("minister NOT (tax OR budget)", '"minister" -("tax" OR "budget")'),
        # An excluded operand may come first or follow AND.
        ("NOT tax minister", '"minister" -"tax"'),
        ("minister AND NOT tax", '"minister" -"tax"'),
        ("NOT tax AND minister", '"minister" -"tax"'),
        # Brackets around one term change nothing.
        ("((tax))", '"tax"'),
        # An operand that a group already has is used once, at its first position.
        ("tax cut tax", '"tax" "cut"'),
        ("tax OR cut OR tax", '"tax" OR "cut"'),
        ("tax OR tax", '"tax"'),
        ('tax "tax" (tax)', '"tax"'),
        ("minister NOT tax NOT tax", '"minister" -"tax"'),
        ("(tax cut) (tax cut)", '"tax" "cut"'),
        ("(tax tax) OR (cut war) OR (cut war)", '"tax" OR ("cut" "war")'),
        # These are not repeats: other case, other order, wanted and excluded, or another group.
        ("tax Tax", '"tax" "Tax"'),
        ("(tax cut) OR (cut tax)", '("tax" "cut") OR ("cut" "tax")'),
        ("tax NOT tax", '"tax" -"tax"'),
        ("tax (tax OR cut)", '"tax" ("tax" OR "cut")'),
        # Operators are whole unquoted words in capitals.
        ("tax and budget or not cut", '"tax" "and" "budget" "or" "not" "cut"'),
        ("And Or Not", '"And" "Or" "Not"'),
        ("ANDROID ORACLE NOTE", '"ANDROID" "ORACLE" "NOTE"'),
        ('tax "AND" budget', '"tax" "AND" "budget"'),
        ('"OR"', '"OR"'),
        ('"tax OR budget"', '"tax OR budget"'),
        # A quote or bracket ends a word, so no spaces are needed around it.
        ("tax AND(budget OR cut)", '"tax" ("budget" OR "cut")'),
        ("minister NOT(tax)", '"minister" -"tax"'),
        ('tax"prime minister"cut', '"tax" "prime minister" "cut"'),
        ('"minister (tax)"', '"minister (tax)"'),
        # Backslashes are escaped, so none of them can end or extend the PGroonga string.
        (r"C:\temp budget", r'"C:\\temp" "budget"'),
        ('"tax\\" budget', r'"tax\\" "budget"'),
        # PGroonga's own operators are plain text.
        ("-tax", '"-tax"'),
        ("tax* +budget", '"tax*" "+budget"'),
        ("content:@tax ~cut >war <peace", '"content:@tax" "~cut" ">war" "<peace"'),
        ("tax|budget", '"tax|budget"'),
        ("COVID-19", '"COVID-19"'),
        # Any whitespace separates words, including NUL, which Postgres cannot store.
        ("  tax\t\nbudget  ", '"tax" "budget"'),
        ("tax\x00budget", '"tax" "budget"'),
        ("首相 OR 税金", '"首相" OR "税金"'),
        ("首相\u3000税金", '"首相" "税金"'),
    ],
)
def test_builds_the_pgroonga_query(q: str, pgroonga: str):
    assert parse_query(q).pgroonga == pgroonga


@pytest.mark.parametrize(
    ("q", "semantic_text", "highlight_terms", "excluded"),
    [
        pytest.param("tax AND budget OR cut", "tax budget cut", ("tax", "budget", "cut"), None, id="operators"),
        pytest.param(
            'cut "prime minister" (tax OR "AND")',
            "cut prime minister tax AND",
            ("cut", "prime minister", "tax", "AND"),
            None,
            id="phrases and brackets",
        ),
        pytest.param(r"C:\temp COVID-19", r"C:\temp COVID-19", (r"C:\temp", "COVID-19"), None, id="not escaped"),
        pytest.param("首相 NOT 税金", "首相", ("首相",), '"税金"', id="Japanese"),
        pytest.param("NOT tax minister budget", "minister budget", ("minister", "budget"), '"tax"', id="NOT first"),
        pytest.param(
            "minister NOT tax NOT cut", "minister", ("minister",), '"tax" OR "cut"', id="several excluded terms"
        ),
        pytest.param(
            "(minister NOT tax) OR (budget NOT cut)",
            "minister budget",
            ("minister", "budget"),
            '"tax" OR "cut"',
            id="excluded in brackets",
        ),
        pytest.param(
            r'minister NOT (tax budget) NOT "C:\temp"',
            "minister",
            ("minister",),
            r'("tax" "budget") OR "C:\\temp"',
            id="excluded group and phrase",
        ),
        # "minister budget" matches this query, so "budget" itself is not excluded.
        pytest.param(
            "minister NOT (tax NOT budget) NOT cut",
            "minister",
            ("minister",),
            '("tax" -"budget") OR "cut"',
            id="NOT inside NOT",
        ),
        # The text to embed stays as typed.
        pytest.param(
            '(tax cut NOT war) OR (tax "tax" Tax NOT war)',
            "tax cut tax tax Tax",
            ("tax", "cut", "Tax"),
            '"war"',
            id="repeats",
        ),
        pytest.param(
            "minister NOT (tax cut) NOT war NOT (tax cut)",
            "minister",
            ("minister",),
            '("tax" "cut") OR "war"',
            id="repeated excluded group",
        ),
    ],
)
def test_separates_wanted_and_excluded_terms(
    q: str, semantic_text: str, highlight_terms: tuple[str, ...], excluded: str | None
):
    query = parse_query(q)

    assert query.semantic_text == semantic_text
    assert query.highlight_terms == highlight_terms
    assert query.excluded == excluded


@pytest.mark.parametrize(
    ("q", "message"),
    [
        ('"prime minister', "quote"),
        ('tax "', "quote"),
        ('("tax)', "quote"),
        ('tax ""', "quote"),
        ('tax "  "', "quote"),
        ("(tax OR budget", "bracket"),
        ("tax)", "bracket"),
        (")tax(", "bracket"),
        ("tax ()", "bracket"),
        ("(" * 500, "bracket"),
        ("tax AND", r"\bAND\b"),
        ("AND tax", r"\bAND\b"),
        ("(tax AND) budget", r"\bAND\b"),
        ("OR tax", r"\bOR\b"),
        ("tax OR OR budget", r"\bOR\b"),
        ("tax AND OR budget", r"\b(AND|OR)\b"),
        ("NOT", r"\bNOT\b"),
        ("minister NOT", r"\bNOT\b"),
        ("NOT NOT tax", r"\bNOT\b"),
        ("NOT tax", r"\bNOT\b|(?i:exclu)"),
        ("NOT tax NOT budget", r"\bNOT\b|(?i:exclu)"),
        ("minister (NOT tax)", r"\bNOT\b|(?i:exclu)"),
        ("tax OR NOT budget", r"\bNOT\b|(?i:exclu)"),
        (" \x00 ", "no words to search for"),
    ],
)
def test_invalid_query_says_what_is_wrong(q: str, message: str):
    with pytest.raises(SearchQueryError, match=message if message.startswith("\\") else f"(?i:{message})"):
        parse_query(q)


@pytest.mark.parametrize("opening", ["(", "(a ", "(a OR b ", "a NOT ("])
def test_brackets_nest_at_most_ten_deep(opening: str):
    def nested(depth: int) -> str:
        return opening * depth + "tax" + ")" * depth

    # Closed groups do not count, so the ones next to the nested group change nothing.
    assert '"tax"' in parse_query(f"(cut) {nested(10)} {'(war) ' * 20}").pgroonga
    with pytest.raises(SearchQueryError, match="(?i:bracket)") as error:
        parse_query(nested(11))
    assert "10" in str(error.value)
