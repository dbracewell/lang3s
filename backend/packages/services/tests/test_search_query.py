"""Stories 204-sentence-search-api, 220-keyword-matching, 206-document-search-api and
221-common-words-in-sentence-search: the query syntax of search.
"""

from collections.abc import Collection

import pytest

from lang3s.services.domain.search.query import SearchQueryError, parse_query


@pytest.mark.parametrize(
    ("q", "pgroonga"),
    [
        # A space means the same as OR.
        ("tax budget", '"tax" OR "budget"'),
        ("tax OR budget", '"tax" OR "budget"'),
        ("tax AND budget", '"tax" "budget"'),
        ('"prime minister"', '"prime minister"'),
        ('climate "prime minister" tax', '"climate" OR "prime minister" OR "tax"'),
        ("minister (tax OR budget)", '"minister" OR ("tax" OR "budget")'),
        # AND binds tighter than OR, so it joins only the terms next to it.
        ("climate policy AND tax", '"climate" OR ("policy" "tax")'),
        ("climate AND policy tax", '("climate" "policy") OR "tax"'),
        ("climate policy AND tax AND budget cut", '"climate" OR ("policy" "tax" "budget") OR "cut"'),
        ("tax AND budget cut AND war", '("tax" "budget") OR ("cut" "war")'),
        ("tax OR budget cut", '"tax" OR "budget" OR "cut"'),
        ("tax AND budget OR cut", '("tax" "budget") OR "cut"'),
        ("(climate policy) AND tax", '("climate" OR "policy") "tax"'),
        ("tax AND (climate policy)", '"tax" ("climate" OR "policy")'),
        ("(tax OR budget) cut", '("tax" OR "budget") OR "cut"'),
        # NOT excludes from everything in the same brackets, wherever it stands.
        ("minister NOT tax", '"minister" -"tax"'),
        ("NOT tax minister", '"minister" -"tax"'),
        ("minister AND NOT tax", '"minister" -"tax"'),
        ("NOT tax AND minister", '"minister" -"tax"'),
        ("tax OR cut NOT war", '("tax" OR "cut") -"war"'),
        ("tax cut NOT war", '("tax" OR "cut") -"war"'),
        ("tax OR NOT budget cut", '("tax" OR "cut") -"budget"'),
        ("NOT war tax cut", '("tax" OR "cut") -"war"'),
        ("minister NOT tax budget", '("minister" OR "budget") -"tax"'),
        ("tax AND cut NOT war", '"tax" "cut" -"war"'),
        ("tax cut AND NOT war", '("tax" OR "cut") -"war"'),
        ("tax AND NOT war AND cut", '"tax" "cut" -"war"'),
        ("tax NOT war AND cut", '("tax" OR "cut") -"war"'),
        ("tax AND NOT war cut", '("tax" OR "cut") -"war"'),
        ("climate policy AND tax NOT war", '("climate" OR ("policy" "tax")) -"war"'),
        ("tax NOT war cut NOT budget", '("tax" OR "cut") -"war" -"budget"'),
        ("(minister NOT tax) OR budget", '("minister" -"tax") OR "budget"'),
        ("(minister NOT tax) budget", '("minister" -"tax") OR "budget"'),
        ("minister NOT (tax OR budget)", '"minister" -("tax" OR "budget")'),
        ("minister NOT (tax AND budget)", '"minister" -("tax" "budget")'),
        # Brackets around one term change nothing.
        ("((tax))", '"tax"'),
        # An operand that a group already has is used once, at its first position.
        ("tax cut tax", '"tax" OR "cut"'),
        ("tax OR cut OR tax", '"tax" OR "cut"'),
        ("tax AND cut AND tax", '"tax" "cut"'),
        ("tax OR tax", '"tax"'),
        ("tax AND tax", '"tax"'),
        ('tax "tax" (tax)', '"tax"'),
        ("minister NOT tax NOT tax", '"minister" -"tax"'),
        ("(tax cut) (tax cut)", '"tax" OR "cut"'),
        ("(tax tax) OR (cut AND war) OR (cut AND war)", '"tax" OR ("cut" "war")'),
        # These are not repeats: other case, other order, wanted and excluded, or another group.
        ("tax Tax", '"tax" OR "Tax"'),
        ("(tax AND cut) OR (cut AND tax)", '("tax" "cut") OR ("cut" "tax")'),
        ("tax NOT tax", '"tax" -"tax"'),
        ("tax (tax OR cut)", '"tax" OR ("tax" OR "cut")'),
        # Operators are whole unquoted words in capitals, without punctuation.
        ("tax and budget or not cut", '"tax" OR "and" OR "budget" OR "or" OR "not" OR "cut"'),
        ("And Or Not", '"And" OR "Or" OR "Not"'),
        ("ANDROID ORACLE NOTE", '"ANDROID" OR "ORACLE" OR "NOTE"'),
        ("tax AND, budget", '"tax" OR "AND" OR "budget"'),
        ('tax "AND" budget', '"tax" OR "AND" OR "budget"'),
        ('"OR"', '"OR"'),
        ('"tax OR budget"', '"tax OR budget"'),
        # A quote or bracket ends a word, so no spaces are needed around it.
        ("tax AND(budget OR cut)", '"tax" ("budget" OR "cut")'),
        ("minister NOT(tax)", '"minister" -"tax"'),
        ('tax"prime minister"cut', '"tax" OR "prime minister" OR "cut"'),
        ('"minister (tax)"', '"minister (tax)"'),
        # Unquoted words lose the punctuation at both ends, but not inside.
        ("¿taxes?", '"taxes"'),
        ("¡¿'taxes'?!...", '"taxes"'),
        ("tax, budget; (cut).", '"tax" OR "budget" OR "cut"'),
        ("“tax” —budget— _cut_", '"tax" OR "budget" OR "cut"'),
        ("「首相」、税金。", '"首相」、税金"'),
        ("COVID-19 U.S. .NET don't", '"COVID-19" OR "U.S" OR "NET" OR "don\'t"'),
        ("tax? tax", '"tax"'),
        # Symbols, and the marks # @ % &, can be part of a name.
        ("C++ C# #metoo 50% @minister AT&", '"C++" OR "C#" OR "#metoo" OR "50%" OR "@minister" OR "AT&"'),
        ("¿C++? (C#), 50%. $5!", '"C++" OR "C#" OR "50%" OR "$5"'),
        ("50％ ＃metoo ＠minister AT＆", '"50％" OR "＃metoo" OR "＠minister" OR "AT＆"'),
        # A word of only punctuation is ignored.
        ("tax - budget", '"tax" OR "budget"'),
        ("... tax AND — budget ?", '"tax" "budget"'),
        ("minister NOT - tax", '"minister" -"tax"'),
        ("R & D", '"R" OR "D"'),
        ("tax AND & budget", '"tax" "budget"'),
        ("tax # @ % ＆ ?# budget", '"tax" OR "budget"'),
        # A symbol is not punctuation.
        ("tax + budget", '"tax" OR "+" OR "budget"'),
        # Quoted text stays as typed.
        ('"¿taxes?" "tax*"', '"¿taxes?" OR "tax*"'),
        # Backslashes are escaped, so none of them can end or extend the PGroonga string.
        (r"C:\temp budget", r'"C:\\temp" OR "budget"'),
        ("tax\\ budget", '"tax" OR "budget"'),
        ("tax\\+ budget", r'"tax\\+" OR "budget"'),
        ('"tax\\" budget', r'"tax\\" OR "budget"'),
        # PGroonga's own operators are plain text.
        ("-tax", '"tax"'),
        ("tax* +budget", '"tax" OR "+budget"'),
        ("content:@tax ~cut >war <peace", '"content:@tax" OR "~cut" OR ">war" OR "<peace"'),
        ("tax|budget", '"tax|budget"'),
        # Any whitespace separates words, including NUL, which Postgres cannot store.
        ("  tax\t\nbudget  ", '"tax" OR "budget"'),
        ("tax\x00budget", '"tax" OR "budget"'),
        ("首相 OR 税金", '"首相" OR "税金"'),
        ("首相\u3000税金", '"首相" OR "税金"'),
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
            r'("tax" OR "budget") OR "C:\\temp"',
            id="excluded group and phrase",
        ),
        pytest.param(
            "NOT war minister AND budget cut",
            "minister budget cut",
            ("minister", "budget", "cut"),
            '"war"',
            id="AND next to a space",
        ),
        # Only the text to embed keeps the punctuation, because the model knows what it means.
        pytest.param(
            '¿Taxes? - budget, "U.S." C# NOT (cut! AND war?) NOT ...peace',
            "¿Taxes? budget, U.S. C#",
            ("Taxes", "budget", "U.S.", "C#"),
            '("cut" "war") OR "peace"',
            id="punctuation",
        ),
        pytest.param("tax tax? Tax", "tax tax? Tax", ("tax", "Tax"), None, id="repeats after punctuation"),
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
            '("tax" OR "cut") OR "war"',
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
        ("NOT tax OR budget", r"\b(NOT|OR)\b|(?i:exclu)"),
        (" \x00 ", "no words to search for"),
        # A word of only punctuation counts as not typed.
        ("?!", "no words to search for"),
        ("... — ¿?", "no words to search for"),
        ("&", "no words to search for"),
        ("# %", "no words to search for"),
        ("NOT ?", r"\bNOT\b"),
        ("tax AND ?", r"\bAND\b"),
        ("? OR tax", r"\bOR\b"),
        ("tax (?)", "bracket"),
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


@pytest.mark.parametrize(
    ("q", "loose_words"),
    [
        ("tax", ("tax",)),
        ("the capital of France", ("the", "capital", "of", "France")),
        ("the OR tax", ("the", "tax")),
        # As in the keyword query: without punctuation and repeats, but in the case that was typed.
        ("¿The? tax, the (tax)", ("The", "tax", "the")),
        # Quotes and AND make a word deliberate.
        ('"the" tax "prime minister"', ("tax",)),
        ("the AND tax", ()),
        ("the capital AND tax of", ("the", "of")),
        ("the AND NOT war tax", ("tax",)),
        # A word is loose if it is typed loosely at least once.
        ('"the" the AND tax the', ("the",)),
        # An AND next to brackets joins the group and not the words in it.
        ("(the france) AND tax", ("the", "france")),
        ("tax AND ((the france) AND of)", ("the", "france")),
        ("(the AND tax) france", ("france",)),
        # Excluded words are not searched for.
        ("minister NOT the", ("minister",)),
        ("minister NOT (the tax) NOT (of (war))", ("minister",)),
        ("minister (tax NOT the)", ("minister", "tax")),
    ],
)
def test_loose_words_are_the_wanted_words_without_quotes_or_and(q: str, loose_words: tuple[str, ...]):
    assert tuple(parse_query(q).loose_words) == loose_words


@pytest.mark.parametrize(
    ("q", "common", "pgroonga"),
    [
        # The query without the common words decides what matches. The whole query adds their score.
        ("what capital", {"what"}, '"capital" ("what" OR "capital")'),
        ("the tax cut", {"the"}, '("tax" OR "cut") ("the" OR "tax" OR "cut")'),
        ("the capital of france", {"the", "of"}, '("capital" OR "france") ("the" OR "capital" OR "of" OR "france")'),
        ('the "prime minister"', {"the"}, '"prime minister" ("the" OR "prime minister")'),
        ("The tax", {"The"}, '"tax" ("The" OR "tax")'),
        ("the climate AND policy", {"the"}, '("climate" "policy") ("the" OR ("climate" "policy"))'),
        ("(the france) (of spain)", {"the", "of"}, '("france" OR "spain") (("the" OR "france") OR ("of" OR "spain"))'),
        # Only the loose one of two equal words is dropped.
        ("the (the AND tax)", {"the"}, '("the" "tax") ("the" OR ("the" "tax"))'),
        ("(the france) AND tax", {"the"}, '("france" "tax") (("the" OR "france") "tax")'),
        ("((the of) france) AND tax", {"the", "of"}, '("france" "tax") ((("the" OR "of") OR "france") "tax")'),
        # A group of common words is dropped like a common word, but not if AND joins it.
        ("(the of) tax", {"the", "of"}, '"tax" (("the" OR "of") OR "tax")'),
        ("(the of) AND tax", {"the", "of"}, '("the" OR "of") "tax"'),
        ("(the) AND tax", {"the"}, '"the" "tax"'),
        ("((the of) a) AND tax", {"the", "of", "a"}, '(("the" OR "of") OR "a") "tax"'),
        # Without the common words, nothing would be left to search for.
        ("the", {"the"}, '"the"'),
        ("the of", {"the", "of"}, '"the" OR "of"'),
        ("the (of a)", {"the", "of", "a"}, '"the" OR ("of" OR "a")'),
        ("the NOT war", {"the"}, '"the" -"war"'),
        # Nothing is dropped.
        ("tax cut", (), '"tax" OR "cut"'),
        ("tax cut", {"the"}, '"tax" OR "cut"'),
        ('"the" tax', {"the"}, '"the" OR "tax"'),
        ("the AND tax", {"the"}, '"the" "tax"'),
        ("tax NOT the", {"the"}, '"tax" -"the"'),
        # What is excluded stays excluded.
        ("the tax NOT war", {"the"}, '("tax" -"war") (("the" OR "tax") -"war")'),
        ("the tax NOT (the cut)", {"the"}, '("tax" -("the" OR "cut")) (("the" OR "tax") -("the" OR "cut"))'),
    ],
)
def test_common_words_do_not_match_by_themselves(q: str, common: Collection[str], pgroonga: str):
    query, without_common = parse_query(q, common=common), parse_query(q)

    assert query.pgroonga == pgroonga
    # Common words are still embedded.
    for name in ("semantic_text", "excluded", "loose_words"):
        assert getattr(query, name) == getattr(without_common, name)


@pytest.mark.parametrize(
    ("q", "common", "highlight_terms"),
    [
        ("the capital of france", {"the", "of"}, ("capital", "france")),
        ("(the of) tax", {"the", "of"}, ("tax",)),
        ("minister (the NOT war)", {"the"}, ("minister",)),
        ("tax the NOT (of the)", {"the", "of"}, ("tax",)),
        # An AND next to brackets joins the group, so a common word in it is ignored if the group has another word.
        ("(the france) AND tax", {"the"}, ("france", "tax")),
        ("((the of) france) AND tax", {"the", "of"}, ("france", "tax")),
        # If it has no other word, its common words are used.
        ("(the of) AND tax", {"the", "of"}, ("the", "of", "tax")),
        ("((the of) a) AND tax", {"the", "of", "a"}, ("the", "of", "a", "tax")),
        ("(the NOT war) AND tax", {"the"}, ("the", "tax")),
        # A word that is ignored in one place can be used in another.
        ('the "the" tax', {"the"}, ("the", "tax")),
        ("the (the AND tax) of", {"the", "of"}, ("the", "tax")),
        # If all words are common, all are used.
        ("the of", {"the", "of"}, ("the", "of")),
        ("the (of a) NOT war", {"the", "of", "a"}, ("the", "of", "a")),
    ],
)
def test_highlight_terms_are_those_used_for_matching(q: str, common: Collection[str], highlight_terms: tuple[str, ...]):
    assert parse_query(q, common=common).highlight_terms == highlight_terms
