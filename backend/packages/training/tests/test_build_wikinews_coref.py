"""Story 126: the build_wikinews_coref command that builds an LLM-annotated Wikinews coreference corpus.

AC1 (pinned dataset, seeded hash sampling, ``PATH.meta.json`` with source, dump date, license, seed and counts),
AC2 (annotation through ``get_agent`` written as ``<m c="ID">`` JSONL that story 125's reader accepts, with the model
name and article id), AC3 (rejected, counted and logged annotations), AC4 (resume and atomic per-article appends),
AC5 (offline tests with a fake article source and a fake agent).

The module under test is imported inside each test so a missing module fails every test, not collection.
"""

import importlib
import json
import logging
import os
import random
import re
import runpy
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

MODULE = "lang3s.training.coref.build_wikinews_coref"
PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
REASONS = ("text_mismatch", "unbalanced", "overlap", "type_conflict")


def _mod() -> ModuleType:
    return importlib.import_module(MODULE)


# --- fixtures and fakes ------------------------------------------------------------------------------------------

NAMES = ["Alice Brown", "Omar Haddad", "Mei Lin", "Pedro Alvarez", "Ingrid Olsen", "Kofi Mensah", "Sara Novak"]
CITIES = ["Springfield", "Lyon", "Osaka", "Cordoba", "Bergen", "Kumasi", "Zagreb"]


def _row(i: int, *, title: str | None = None, text: str | None = None) -> dict[str, str]:
    name, city = NAMES[i % len(NAMES)], CITIES[i % len(CITIES)]
    # The default text is already normalized (single spaces, no line breaks), so it is the article text main() sends.
    title = title if title is not None else f"{name} opens bridge in {city} ({i})"
    url = f"https://en.wikinews.org/wiki/Story_{i}"
    if text is None:
        text = (
            f"Mayor {name} visited {city} on day {i}. She said {city} would get a new bridge. "
            f"Residents of {city} welcomed the plan."
        )
    return {"title": title, "url": url, "text": text}


def _marked(row: Mapping[str, str]) -> str:
    """A valid typed annotation of a row built by ``_row`` (or the text unchanged when it has no known names)."""
    text = row["text"]
    for name, city in zip(NAMES, CITIES, strict=True):
        if f"Mayor {name}" in text and city in text:
            text = text.replace(f"Mayor {name}", f'<m c="1" t="PERSON">Mayor {name}</m>', 1)
            text = text.replace(" She ", ' <m c="1" t="PERSON">She</m> ', 1)
            text = text.replace(city, f'<m c="2" t="GPE">{city}</m>')
            return text
    return text


def _untyped(marked: str) -> str:
    return re.sub(r'\s+t="[^"]*"', "", marked)


class FakeAgent:
    """Answers ``run_sync(prompt)`` with the response whose article text appears in the prompt."""

    def __init__(
        self,
        responses: Mapping[str, str],
        *,
        fail_on: int | None = None,
        on_call: Callable[[int], None] | None = None,
    ) -> None:
        self.responses = dict(responses)
        self.fail_on = fail_on
        self.on_call = on_call
        self.prompts: list[str] = []
        self.answered: list[str] = []

    def run_sync(self, prompt: str, *args: Any, **kwargs: Any) -> SimpleNamespace:
        self.prompts.append(prompt)
        if self.on_call is not None:
            self.on_call(len(self.prompts))
        if self.fail_on is not None and len(self.prompts) == self.fail_on:
            raise RuntimeError("simulated agent failure")
        for text, marked in self.responses.items():
            if text in prompt:
                self.answered.append(text)
                return SimpleNamespace(output=_mod().CorefAnnotation(marked_text=marked))
        raise AssertionError(f"prompt does not contain a known article text: {prompt[:200]!r}")


def _agent_for(rows: list[dict[str, str]], **kwargs: Any) -> FakeAgent:
    return FakeAgent({row["text"]: _marked(row) for row in rows}, **kwargs)


class RecordingRows:
    """A fake article source that counts how many rows the consumer pulled."""

    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows
        self.consumed = 0

    def __iter__(self) -> Iterator[dict[str, str]]:
        for row in self.rows:
            self.consumed += 1
            yield row


@pytest.fixture(autouse=True)
def model_name(monkeypatch: pytest.MonkeyPatch) -> str:
    from lang3s.core.config import config

    monkeypatch.setattr(config, "agent_model", "test-model")
    return "test-model"


def _no_defaults(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the real article loader and ``get_agent`` with recorders, so a test can assert neither ran."""
    import lang3s.ml.agent as agent_module

    calls: list[str] = []

    def load_articles(*args: Any, **kwargs: Any):
        calls.append("load_articles")
        return iter([])

    def get_agent(*args: Any, **kwargs: Any):
        calls.append("get_agent")
        raise AssertionError("get_agent must not be called")

    monkeypatch.setattr(_mod(), "load_articles", load_articles)
    monkeypatch.setattr(agent_module, "get_agent", get_agent)
    return calls


def _meta_path(output: Path) -> Path:
    return Path(str(output) + ".meta.json")


def _rejected_path(output: Path) -> Path:
    return Path(str(output) + ".rejected.jsonl")


def _records(output: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line.strip()]


def _meta(output: Path) -> dict[str, Any]:
    return json.loads(_meta_path(output).read_text(encoding="utf-8"))


def _run(output: Path, rows: list[dict[str, str]], agent: Any, *extra: str) -> int:
    return _mod().main(["--output", str(output), *extra], articles=rows, agent=agent)


# --- AC1: constants ----------------------------------------------------------------------------------------------


def test_constants_pin_the_dataset_revision_dump_date_and_license():
    mod = _mod()
    assert mod.DATASET_NAME == "izumi-lab/wikinews-en-20230728"
    assert mod.DATASET_REVISION == "682cb1079b7b726cdb337275b2343043d10f9fd6"
    assert mod.DUMP_DATE == "2023-07-28"
    assert mod.LICENSE == "CC BY 2.5"


def test_coref_annotation_is_a_pydantic_model_with_marked_text():
    import pydantic

    mod = _mod()
    assert issubclass(mod.CorefAnnotation, pydantic.BaseModel)
    assert mod.CorefAnnotation(marked_text="x").marked_text == "x"
    assert set(mod.CorefAnnotation.model_fields) == {"marked_text"}


# --- AC1: sampling -----------------------------------------------------------------------------------------------


def _many_rows(n: int) -> list[dict[str, str]]:
    return [_row(i, title=f"Wikinews headline number {i}") for i in range(n)]


def test_select_articles_keeps_exactly_the_rows_story_120_is_sampled_keeps():
    from lang3s.training.coref.build_wiki_bio_corpus import is_sampled

    rows = _many_rows(200)
    selected = list(_mod().select_articles(rows, sample_rate=0.5, seed=3))

    expected = [row["title"] for row in rows if is_sampled(row["title"], 3, 0.5)]
    assert [row["title"] for row in selected] == expected
    assert 0 < len(expected) < 200


def test_select_articles_is_deterministic_for_the_same_seed_and_rate():
    rows = _many_rows(200)
    first = [row["title"] for row in _mod().select_articles(rows, sample_rate=0.3, seed=11)]
    second = [row["title"] for row in _mod().select_articles(rows, sample_rate=0.3, seed=11)]
    assert first == second


def test_select_articles_is_independent_of_row_order():
    rows = _many_rows(200)
    shuffled = rows[:]
    random.Random(5).shuffle(shuffled)

    forward = {row["title"] for row in _mod().select_articles(rows, sample_rate=0.4, seed=2)}
    backward = {row["title"] for row in _mod().select_articles(list(reversed(rows)), sample_rate=0.4, seed=2)}
    mixed = {row["title"] for row in _mod().select_articles(shuffled, sample_rate=0.4, seed=2)}
    assert forward == backward == mixed


def test_select_articles_rate_one_keeps_every_row_in_order():
    rows = _many_rows(50)
    selected = list(_mod().select_articles(rows, sample_rate=1.0, seed=99))
    assert [row["title"] for row in selected] == [row["title"] for row in rows]


def test_select_articles_different_seeds_select_different_subsets():
    rows = _many_rows(200)
    a = {row["title"] for row in _mod().select_articles(rows, sample_rate=0.5, seed=0)}
    b = {row["title"] for row in _mod().select_articles(rows, sample_rate=0.5, seed=1)}
    assert a != b


def test_select_articles_drops_repeated_titles_keeping_the_first():
    rows = [_row(0, title="Same headline"), _row(1, title="Other headline"), _row(2, title="Same headline")]
    selected = list(_mod().select_articles(rows, sample_rate=1.0, seed=0))
    assert [row["title"] for row in selected] == ["Same headline", "Other headline"]
    assert selected[0]["url"] == rows[0]["url"]


def test_select_articles_is_lazy():
    rows = RecordingRows(_many_rows(20))
    iterator = _mod().select_articles(rows, sample_rate=1.0, seed=0)
    next(iter(iterator))
    assert rows.consumed < 20


# --- AC3: validate_annotation ------------------------------------------------------------------------------------


VALID_TEXT = "Elon Musk bought Twitter. He renamed it X."
VALID_MARKED = (
    '<m c="1" t="PERSON">Elon Musk</m> bought <m c="2" t="ORG">Twitter</m>. '
    '<m c="1" t="PERSON">He</m> renamed <m c="2" t="ORG">it</m> X.'
)


def test_valid_annotation_is_normalized_to_untyped_tags():
    generated, reason = _mod().validate_annotation(VALID_TEXT, VALID_MARKED)
    assert reason is None
    assert generated == (
        '<m c="1">Elon Musk</m> bought <m c="2">Twitter</m>. <m c="1">He</m> renamed <m c="2">it</m> X.'
    )


def test_annotation_without_mentions_is_accepted_unchanged():
    assert _mod().validate_annotation("Nothing to see here.", "Nothing to see here.") == ("Nothing to see here.", None)


def test_normalization_keeps_non_numeric_cluster_ids_and_every_type():
    text = "The council of Paris met. A storm hit."
    marked = '<m c="e7" t="ORG">The council of <m c="g1" t="GPE">Paris</m></m> met. <m c="x" t="OTHER">A storm</m> hit.'
    generated, reason = _mod().validate_annotation(text, marked)
    assert reason is None
    assert generated == '<m c="e7">The council of <m c="g1">Paris</m></m> met. <m c="x">A storm</m> hit.'


@pytest.mark.parametrize(
    "marked",
    [
        '<m c="1" t="PERSON">the mayor of <m c="2" t="GPE">Paris</m></m> spoke.',
        '<m c="1" t="PERSON"><m c="2" t="GPE">Paris</m> mayor</m> spoke.',
        '<m c="1" t="PERSON">the <m c="3" t="OTHER">city</m> mayor of <m c="2" t="GPE">Paris</m></m> spoke.',
    ],
    ids=["nested-at-end", "nested-at-start", "two-nested"],
)
def test_properly_nested_mentions_are_allowed(marked: str):
    text = re.sub(r"</?m[^>]*>", "", marked)
    generated, reason = _mod().validate_annotation(text, marked)
    assert reason is None
    assert generated == _untyped(marked)


# text_mismatch


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        ("Bob ran home.", '<m c="1" t="PERSON">Bob</m> ran away.'),
        ("Bob  ran home.", '<m c="1" t="PERSON">Bob</m> ran home.'),
        ("Bob ran home.\n", '<m c="1" t="PERSON">Bob</m> ran home.'),
        ("Bob ran home.", ' <m c="1" t="PERSON">Bob</m> ran home.'),
        ("Bob ran home. He slept.", '<m c="1" t="PERSON">Bob</m> ran home.'),
        ("Bob ran home.", '<m c="1" t="PERSON">Bob</m> ran\thome.'),
    ],
    ids=["changed-word", "collapsed-double-space", "dropped-newline", "added-space", "truncated", "tab-for-space"],
)
def test_text_mismatch_is_rejected(text: str, marked: str):
    assert _mod().validate_annotation(text, marked) == (None, "text_mismatch")


def test_exact_text_with_newlines_and_unicode_is_not_a_mismatch():
    text = "Zoë Ångström — the mayor — spoke.\n\nShe left."
    marked = '<m c="1" t="PERSON">Zoë Ångström</m> — the mayor — spoke.\n\n<m c="1" t="PERSON">She</m> left.'
    generated, reason = _mod().validate_annotation(text, marked)
    assert reason is None
    assert generated == _untyped(marked)


# unbalanced


@pytest.mark.parametrize(
    "marked",
    [
        '<m c="1" t="PERSON">Bob ran home.',
        "Bob</m> ran home.",
        '<m c="1" t="PERSON">Bob</m></m> ran home.',
        '<m t="PERSON">Bob</m> ran home.',
        '<m c="1" t="DATE">Bob</m> ran home.',
        '<x c="1" t="PERSON">Bob</x> ran home.',
        '<m c="1" t="PERSON">Bob ran <m c="2" t="OTHER">home</m>.',
    ],
    ids=["unclosed", "stray-close", "extra-close", "missing-c", "unknown-type", "other-tag-name", "unclosed-outer"],
)
def test_unbalanced_or_malformed_tags_are_rejected(marked: str):
    text = "Bob ran home."
    assert _mod().validate_annotation(text, marked) == (None, "unbalanced")


def test_reserved_placeholder_cluster_id_is_unbalanced():
    # Review fix: story 125's reader skips records whose tags still carry c="COREF_ID", so the builder must reject it.
    marked = '<m c="COREF_ID" t="PERSON">Bob</m> ran home.'
    assert _mod().validate_annotation("Bob ran home.", marked) == (None, "unbalanced")


def test_unterminated_opening_tag_without_close_bracket_is_unbalanced():
    # Review fix: an open tag missing its ">" is malformed markup, not a text mismatch.
    marked = '<m c="1" t="PERSON"Bob ran home.'
    assert _mod().validate_annotation("Bob ran home.", marked) == (None, "unbalanced")


# overlap


@pytest.mark.parametrize(
    "marked",
    [
        '<m c="1" t="PERSON"><m c="2" t="PERSON">Bob</m></m> ran home.',
        '<m c="1" t="PERSON"><m c="1" t="PERSON">Bob</m></m> ran home.',
        '<m c="1" t="PERSON"></m>Bob ran home.',
        'Bob ran <m c="3" t="OTHER"></m>home.',
    ],
    ids=["identical-span-two-clusters", "identical-span-same-cluster", "empty-at-start", "empty-in-middle"],
)
def test_identical_spans_and_empty_mentions_are_overlap(marked: str):
    text = "Bob ran home."
    assert _mod().validate_annotation(text, marked) == (None, "overlap")


def test_adjacent_mentions_are_not_overlap():
    text = "BobAlice ran."
    marked = '<m c="1" t="PERSON">Bob</m><m c="2" t="PERSON">Alice</m> ran.'
    generated, reason = _mod().validate_annotation(text, marked)
    assert reason is None
    assert generated == '<m c="1">Bob</m><m c="2">Alice</m> ran.'


# type_conflict


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        (
            "Elon Musk owns X Corp.",
            '<m c="1" t="PERSON">Elon Musk</m> owns <m c="1" t="ORG">X Corp</m>.',
        ),
        (
            "Biden visited France.",
            '<m c="1" t="PERSON">Biden</m> visited <m c="1" t="GPE">France</m>.',
        ),
        (
            "X Corp hired Elon Musk.",
            '<m c="7" t="ORG">X Corp</m> hired <m c="7" t="PERSON">Elon Musk</m>.',
        ),
        (
            "Elon Musk, the boss, runs X Corp.",
            '<m c="1" t="PERSON">Elon Musk</m>, <m c="1" t="OTHER">the boss</m>, runs <m c="1" t="ORG">X Corp</m>.',
        ),
    ],
    ids=["person-org", "person-gpe", "org-then-person", "person-other-org"],
)
def test_cluster_joining_person_with_org_or_gpe_is_a_type_conflict(text: str, marked: str):
    assert _mod().validate_annotation(text, marked) == (None, "type_conflict")


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        (
            "Elon Musk, the boss, spoke.",
            '<m c="1" t="PERSON">Elon Musk</m>, <m c="1" t="OTHER">the boss</m>, spoke.',
        ),
        (
            "Washington said the United States agreed.",
            '<m c="1" t="GPE">Washington</m> said <m c="1" t="ORG">the United States</m> agreed.',
        ),
        (
            "Elon Musk owns X Corp.",
            '<m c="1" t="PERSON">Elon Musk</m> owns <m c="2" t="ORG">X Corp</m>.',
        ),
    ],
    ids=["person-other", "gpe-org", "person-and-org-in-different-clusters"],
)
def test_allowed_type_combinations_are_accepted(text: str, marked: str):
    generated, reason = _mod().validate_annotation(text, marked)
    assert reason is None
    assert generated == _untyped(marked)


# check order when several rules fail


def test_unbalanced_is_reported_before_text_mismatch():
    assert _mod().validate_annotation("Bob ran home.", '<m c="1" t="PERSON">Bob ran away.') == (None, "unbalanced")


def test_overlap_is_reported_before_text_mismatch():
    marked = '<m c="1" t="PERSON"><m c="2" t="PERSON">Bob</m></m> ran away.'
    assert _mod().validate_annotation("Bob ran home.", marked) == (None, "overlap")


def test_text_mismatch_is_reported_before_type_conflict():
    marked = '<m c="1" t="PERSON">Elon Musk</m> sold <m c="1" t="ORG">X Corp</m>.'
    assert _mod().validate_annotation("Elon Musk owns X Corp.", marked) == (None, "text_mismatch")


# --- AC2: written JSONL records and the story 125 reader ---------------------------------------------------------


def test_main_writes_one_record_per_article_with_every_field(tmp_path: Path, model_name: str):
    rows = [_row(0), _row(1)]
    output = tmp_path / "wikinews.jsonl"

    assert _run(output, rows, _agent_for(rows)) == 0

    records = _records(output)
    assert len(records) == 2
    for row, record in zip(rows, records, strict=True):
        assert record["generated_text"] == _untyped(_marked(row))
        assert record["article_id"] == row["url"]
        assert record["url"] == row["url"]
        assert record["title"] == row["title"]
        assert record["model"] == model_name
        assert record["source"] == "wikinews"
        assert record["genre"] == "news"
        assert ' t="' not in record["generated_text"]


def test_model_name_follows_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from lang3s.core.config import config

    monkeypatch.setattr(config, "agent_model", "another-model")
    rows = [_row(0)]
    output = tmp_path / "wikinews.jsonl"
    _run(output, rows, _agent_for(rows))
    assert _records(output)[0]["model"] == "another-model"
    assert _meta(output)["model"] == "another-model"


def test_prompt_contains_the_article_text(tmp_path: Path):
    rows = [_row(0), _row(1)]
    agent = _agent_for(rows)
    _run(tmp_path / "out.jsonl", rows, agent)
    assert len(agent.prompts) == 2
    assert rows[0]["text"] in agent.prompts[0]
    assert rows[1]["text"] in agent.prompts[1]


def _spans(text: str, needle: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(re.escape(needle), text)]


def test_written_jsonl_round_trips_through_story_125_reader(tmp_path: Path):
    from lang3s.training.coref.coref_corpora import read_jsonl

    indices = [0, 3]
    rows = [_row(i) for i in indices]
    output = tmp_path / "wikinews.jsonl"
    _run(output, rows, _agent_for(rows))

    documents = read_jsonl(output)
    assert [doc.text for doc in documents] == [row["text"] for row in rows]
    for i, row, doc in zip(indices, rows, documents, strict=True):
        name, city = NAMES[i], CITIES[i]
        text = row["text"]
        person = {(text.index(f"Mayor {name}"), text.index(f"Mayor {name}") + len(f"Mayor {name}"))}
        person |= {(text.index(" She ") + 1, text.index(" She ") + 4)}
        place = set(_spans(text, city))
        assert {frozenset(cluster) for cluster in doc.clusters} == {frozenset(person), frozenset(place)}


def test_nested_mentions_round_trip_through_story_125_reader(tmp_path: Path):
    from lang3s.training.coref.coref_corpora import read_jsonl

    text = "The mayor of Paris spoke. Paris cheered."
    marked = (
        '<m c="1" t="PERSON">The mayor of <m c="2" t="GPE">Paris</m></m> spoke. <m c="2" t="GPE">Paris</m> cheered.'
    )
    rows = [_row(0, text=text)]
    output = tmp_path / "nested.jsonl"
    _run(output, rows, FakeAgent({text: marked}))

    (doc,) = read_jsonl(output)
    assert doc.text == text
    assert {frozenset(c) for c in doc.clusters} == {frozenset({(0, 18)}), frozenset({(13, 18), (26, 31)})}


# --- AC3: rejection in main --------------------------------------------------------------------------------------


REJECTED_CASES = {
    "text_mismatch": ("Bob ran home.", '<m c="1" t="PERSON">Bob</m> ran away.'),
    "unbalanced": ("Bob ran home.", '<m c="1" t="PERSON">Bob ran home.'),
    "overlap": ("Bob ran home.", '<m c="1" t="PERSON"></m>Bob ran home.'),
    "type_conflict": ("Elon Musk owns X Corp.", '<m c="1" t="PERSON">Elon Musk</m> owns <m c="1" t="ORG">X Corp</m>.'),
}


@pytest.mark.parametrize("reason", REASONS)
def test_rejected_annotation_is_written_to_rejected_file_counted_and_logged(
    tmp_path: Path, reason: str, caplog: pytest.LogCaptureFixture
):
    text, marked = REJECTED_CASES[reason]
    good = _row(1)
    bad = _row(0, text=text)
    rows = [bad, good]
    output = tmp_path / "wikinews.jsonl"

    with caplog.at_level(logging.DEBUG):
        assert _run(output, rows, FakeAgent({text: marked, good["text"]: _marked(good)})) == 0

    assert [r["article_id"] for r in _records(output)] == [good["url"]]
    rejected = [json.loads(line) for line in _rejected_path(output).read_text(encoding="utf-8").splitlines()]
    assert len(rejected) == 1
    assert rejected[0]["article_id"] == bad["url"]
    assert rejected[0]["reason"] == reason

    meta = _meta(output)
    assert meta["rejected"] == {r: (1 if r == reason else 0) for r in REASONS}
    assert meta["written"] == 1
    assert any(reason in record.getMessage() for record in caplog.records), [r.getMessage() for r in caplog.records]


def test_placeholder_cluster_article_is_rejected_and_every_written_article_reads_back(tmp_path: Path):
    from lang3s.training.coref.coref_corpora import read_jsonl

    good = [_row(1), _row(2)]
    bad = _row(0, text="Bob ran home.")
    rows = [good[0], bad, good[1]]
    responses = {row["text"]: _marked(row) for row in good}
    responses[bad["text"]] = '<m c="COREF_ID" t="PERSON">Bob</m> ran home.'
    output = tmp_path / "wikinews.jsonl"

    assert _run(output, rows, FakeAgent(responses)) == 0

    assert [r["article_id"] for r in _records(output)] == [row["url"] for row in good]
    rejected = [json.loads(line) for line in _rejected_path(output).read_text(encoding="utf-8").splitlines()]
    assert [(r["article_id"], r["reason"]) for r in rejected] == [(bad["url"], "unbalanced")]
    meta = _meta(output)
    assert meta["rejected"]["unbalanced"] == 1
    assert len(read_jsonl(output)) == meta["written"] == 2


def test_meta_rejected_counts_default_to_zero_for_every_reason(tmp_path: Path):
    rows = [_row(0)]
    output = tmp_path / "wikinews.jsonl"
    _run(output, rows, _agent_for(rows))
    assert _meta(output)["rejected"] == {r: 0 for r in REASONS}


# --- AC4: resume and atomic appends ------------------------------------------------------------------------------


def test_resume_skips_written_and_rejected_articles_without_agent_calls(tmp_path: Path):
    rows = [_row(i) for i in range(4)]
    output = tmp_path / "wikinews.jsonl"
    output.write_text(
        json.dumps({"generated_text": _untyped(_marked(rows[0])), "article_id": rows[0]["url"]}) + "\n",
        encoding="utf-8",
    )
    _rejected_path(output).write_text(
        json.dumps({"article_id": rows[1]["url"], "reason": "type_conflict"}) + "\n", encoding="utf-8"
    )
    agent = _agent_for(rows)

    assert _run(output, rows, agent) == 0

    assert agent.answered == [rows[2]["text"], rows[3]["text"]]
    assert [r["article_id"] for r in _records(output)] == [rows[0]["url"], rows[2]["url"], rows[3]["url"]]
    meta = _meta(output)
    assert meta["already_done"] == 2
    assert meta["written"] == 2
    assert meta["total_records"] == 3


def test_second_run_after_a_limited_run_completes_without_duplicates(tmp_path: Path):
    rows = [_row(i) for i in range(5)]
    output = tmp_path / "wikinews.jsonl"

    first = _agent_for(rows)
    _run(output, rows, first, "--limit", "2")
    second = _agent_for(rows)
    _run(output, rows, second)

    assert len(first.prompts) == 2
    assert len(second.prompts) == 3
    ids = [r["article_id"] for r in _records(output)]
    assert ids == [row["url"] for row in rows]
    assert _meta(output)["already_done"] == 2
    assert _meta(output)["total_records"] == 5


def test_resume_truncates_a_partial_trailing_line_and_reannotates_it(tmp_path: Path):
    rows = [_row(i) for i in range(3)]
    output = tmp_path / "wikinews.jsonl"
    complete = json.dumps({"generated_text": _untyped(_marked(rows[0])), "article_id": rows[0]["url"]}) + "\n"
    partial = json.dumps({"generated_text": _untyped(_marked(rows[1])), "article_id": rows[1]["url"]})[:40]
    output.write_text(complete + partial, encoding="utf-8")
    agent = _agent_for(rows)

    _run(output, rows, agent)

    assert agent.answered == [rows[1]["text"], rows[2]["text"]]
    content = output.read_text(encoding="utf-8")
    assert content.endswith("\n")
    lines = content.split("\n")[:-1]
    records = [json.loads(line) for line in lines]
    assert [r["article_id"] for r in records] == [row["url"] for row in rows]
    assert _meta(output)["total_records"] == 3


def test_resume_truncates_a_partial_trailing_rejected_line_and_reprocesses_it(tmp_path: Path):
    rows = [_row(i) for i in range(3)]
    output = tmp_path / "wikinews.jsonl"
    complete = json.dumps({"article_id": rows[0]["url"], "reason": "type_conflict"}) + "\n"
    partial = json.dumps({"article_id": rows[1]["url"], "reason": "unbalanced", "marked_text": "x"})[:30]
    _rejected_path(output).write_text(complete + partial, encoding="utf-8")
    agent = _agent_for(rows)

    _run(output, rows, agent)

    assert agent.answered == [rows[1]["text"], rows[2]["text"]]
    content = _rejected_path(output).read_text(encoding="utf-8")
    assert content == "" or content.endswith("\n")
    rejected = [json.loads(line) for line in content.split("\n")[:-1]]
    assert [r["article_id"] for r in rejected] == [rows[0]["url"]]
    assert [r["article_id"] for r in _records(output)] == [rows[1]["url"], rows[2]["url"]]
    assert _meta(output)["already_done"] == 1


def test_agent_error_stops_the_run_and_keeps_earlier_articles(tmp_path: Path):
    rows = [_row(i) for i in range(5)]
    output = tmp_path / "wikinews.jsonl"

    with pytest.raises(RuntimeError, match="simulated agent failure"):
        _run(output, rows, _agent_for(rows, fail_on=4))

    content = output.read_text(encoding="utf-8")
    assert content.endswith("\n")
    lines = content.split("\n")[:-1]
    assert len(lines) == 3
    assert [json.loads(line)["article_id"] for line in lines] == [row["url"] for row in rows[:3]]


def test_rerun_after_an_agent_error_finishes_the_remaining_articles(tmp_path: Path):
    rows = [_row(i) for i in range(5)]
    output = tmp_path / "wikinews.jsonl"
    with pytest.raises(RuntimeError):
        _run(output, rows, _agent_for(rows, fail_on=3))

    agent = _agent_for(rows)
    _run(output, rows, agent)

    assert agent.answered == [row["text"] for row in rows[2:]]
    assert [r["article_id"] for r in _records(output)] == [row["url"] for row in rows]


def test_each_article_is_a_complete_line_on_disk_before_the_next_agent_call(tmp_path: Path):
    rows = [_row(i) for i in range(4)]
    output = tmp_path / "wikinews.jsonl"
    seen: list[int] = []

    def on_call(_: int) -> None:
        content = output.read_text(encoding="utf-8") if output.exists() else ""
        assert content == "" or content.endswith("\n")
        seen.append(len(content.splitlines()))

    _run(output, rows, _agent_for(rows, on_call=on_call))
    assert seen == [0, 1, 2, 3]


class _SpyFile:
    """Wraps a real file object and records each write to the output or rejected file."""

    def __init__(self, handle: Any, path: Path, events: list[tuple[Any, ...]]) -> None:
        self._handle = handle
        self.path = path
        self._events = events

    def write(self, data: Any) -> int:
        self._events.append(("write", self.path, data))
        return self._handle.write(data)

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def __enter__(self) -> "_SpyFile":
        self._handle.__enter__()
        return self

    def __exit__(self, *exc: Any) -> Any:
        return self._handle.__exit__(*exc)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._handle)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._handle, name)


def test_each_record_is_one_complete_line_written_then_fsynced_before_the_next_agent_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import builtins
    import io

    output = tmp_path / "wikinews.jsonl"
    rejected_path = _rejected_path(output)
    targets = {str(output.resolve()): output, str(rejected_path.resolve()): rejected_path}
    events: list[tuple[Any, ...]] = []
    spies: list[_SpyFile] = []
    real_open = io.open
    real_fsync = os.fsync

    def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        handle = real_open(file, *args, **kwargs)
        if isinstance(file, (str, os.PathLike)):
            target = targets.get(str(Path(os.fspath(file)).resolve()))
            if target is not None:
                spy = _SpyFile(handle, target, events)
                spies.append(spy)
                return spy
        return handle

    def spy_fsync(fd: int) -> None:
        real_fsync(fd)
        for spy in spies:
            if not spy.closed and spy.fileno() == fd:
                with real_open(spy.path, "rb") as check:
                    on_disk = check.read().decode("utf-8")
                events.append(("fsync", spy.path, on_disk))
                return
        # Any other descriptor (for example the metadata temp file) is not an article append.

    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    text, marked = REJECTED_CASES["type_conflict"]
    rows = [_row(0), _row(1, text=text), _row(2), _row(3, text="Bob ran home.")]
    responses = {rows[0]["text"]: _marked(rows[0]), rows[2]["text"]: _marked(rows[2])}
    responses[text] = marked
    responses["Bob ran home."] = '<m c="1" t="PERSON">Bob ran home.'
    expected = [(output, rows[0]), (rejected_path, rows[1]), (output, rows[2]), (rejected_path, rows[3])]

    def on_call(n: int) -> None:
        events.append(("agent", n))

    _run(output, rows, FakeAgent(responses, on_call=on_call))

    # Split the event stream into the slice that follows each agent call.
    agent_positions = [i for i, event in enumerate(events) if event[0] == "agent"]
    assert [events[i][1] for i in agent_positions] == [1, 2, 3, 4]
    assert all(event[0] != "write" for event in events[: agent_positions[0]])
    bounds = [*agent_positions[1:], len(events)]
    for (path, row), start, end in zip(expected, agent_positions, bounds, strict=True):
        file_events = events[start + 1 : end]
        assert [(event[0], event[1]) for event in file_events] == [("write", path), ("fsync", path)], file_events
        line = file_events[0][2]
        assert line.endswith("\n") and line.count("\n") == 1, line
        assert json.loads(line)["article_id"] == row["url"]
        assert file_events[1][2].endswith(line), "the line must be flushed to disk when fsync runs"


def test_rejected_articles_are_appended_as_complete_lines(tmp_path: Path):
    text, marked = REJECTED_CASES["type_conflict"]
    rows = [_row(0, text=text), _row(1, text="Bob ran home.")]
    output = tmp_path / "wikinews.jsonl"
    _run(output, rows, FakeAgent({text: marked, "Bob ran home.": '<m c="1" t="PERSON">Bob ran home.'}))

    content = _rejected_path(output).read_text(encoding="utf-8")
    assert content.endswith("\n")
    reasons = [json.loads(line)["reason"] for line in content.split("\n")[:-1]]
    assert reasons == ["type_conflict", "unbalanced"]


# --- --limit and --max-chars -------------------------------------------------------------------------------------


def test_limit_caps_agent_calls_in_one_run(tmp_path: Path):
    rows = [_row(i) for i in range(5)]
    output = tmp_path / "wikinews.jsonl"
    agent = _agent_for(rows)

    assert _run(output, rows, agent, "--limit", "2") == 0

    assert len(agent.prompts) == 2
    assert len(_records(output)) == 2
    assert _meta(output)["written"] == 2


def test_limit_counts_rejected_agent_calls(tmp_path: Path):
    text, marked = REJECTED_CASES["text_mismatch"]
    rows = [_row(0, text=text), _row(1), _row(2)]
    agent = FakeAgent({text: marked, **{row["text"]: _marked(row) for row in rows[1:]}})
    output = tmp_path / "wikinews.jsonl"

    _run(output, rows, agent, "--limit", "2")

    assert len(agent.prompts) == 2
    assert len(_records(output)) == 1


def test_limit_does_not_count_skipped_articles(tmp_path: Path):
    rows = [_row(i) for i in range(4)]
    output = tmp_path / "wikinews.jsonl"
    output.write_text(json.dumps({"generated_text": "x", "article_id": rows[0]["url"]}) + "\n", encoding="utf-8")
    agent = _agent_for(rows)

    _run(output, rows, agent, "--limit", "2")

    assert agent.answered == [rows[1]["text"], rows[2]["text"]]


def test_max_chars_skips_longer_articles_without_calling_the_agent(tmp_path: Path):
    at_limit = _row(0, text="a" * 99 + ".")
    over_limit = _row(1, text="b" * 100 + ".")
    rows = [at_limit, over_limit]
    agent = FakeAgent({at_limit["text"]: at_limit["text"], over_limit["text"]: over_limit["text"]})
    output = tmp_path / "wikinews.jsonl"

    _run(output, rows, agent, "--max-chars", "100")

    assert agent.answered == [at_limit["text"]]
    assert [r["article_id"] for r in _records(output)] == [at_limit["url"]]
    assert _meta(output)["too_long"] == 1


def test_max_chars_defaults_to_12000(tmp_path: Path):
    at_limit = _row(0, text="a" * 11999 + ".")
    over_limit = _row(1, text="b" * 12000 + ".")
    rows = [at_limit, over_limit]
    agent = FakeAgent({at_limit["text"]: at_limit["text"], over_limit["text"]: over_limit["text"]})
    output = tmp_path / "wikinews.jsonl"

    _run(output, rows, agent)

    assert agent.answered == [at_limit["text"]]
    assert _meta(output)["too_long"] == 1


# --- article text normalization (review follow-up) --------------------------------------------------------------
#
# A real run rejected every article as text_mismatch because the LLM rewrote whitespace (``\xa0`` -> space, moved
# ``\n``). The approved fix: main() normalizes each article once with ``lang3s.core.normalizers.normalize_text`` (the
# same normalization the lang3s.nlp plain-text parser applies) and uses that text for --max-chars, the prompt and the
# strict exact-text validation. ``validate_annotation`` itself stays strict.

RAW_ARTICLE = "Bob\xa0Smith said\xa0\nhe left.\n\n\nThe \u201cteam\u201d won."


class FixedAgent:
    """Answers every ``run_sync(prompt)`` with the same marked text and records the prompts."""

    def __init__(self, marked: str) -> None:
        self.marked = marked
        self.prompts: list[str] = []

    def run_sync(self, prompt: str, *args: Any, **kwargs: Any) -> SimpleNamespace:
        self.prompts.append(prompt)
        return SimpleNamespace(output=_mod().CorefAnnotation(marked_text=self.marked))


def _normalized_marked(normalized: str) -> str:
    assert normalized.startswith("Bob Smith ")
    return '<m c="1" t="PERSON">Bob Smith</m>' + normalized[len("Bob Smith") :]


def test_prompt_contains_the_normalized_article_text_not_the_raw_whitespace(tmp_path: Path):
    from lang3s.core.normalizers import normalize_text

    normalized = normalize_text(RAW_ARTICLE)
    assert normalized == 'Bob Smith said he left. The "team" won.'
    agent = FixedAgent(_normalized_marked(normalized))

    _run(tmp_path / "out.jsonl", [_row(0, text=RAW_ARTICLE)], agent)

    assert len(agent.prompts) == 1
    prompt = agent.prompts[0]
    assert normalized in prompt
    assert "\xa0" not in prompt
    assert "\u201c" not in prompt and "\u201d" not in prompt
    assert "said\xa0\nhe" not in prompt
    assert "\n\n\n" not in prompt


def test_annotation_of_the_normalized_text_is_accepted_and_reads_back(tmp_path: Path):
    from lang3s.core.normalizers import normalize_text
    from lang3s.training.coref.coref_corpora import read_jsonl

    normalized = normalize_text(RAW_ARTICLE)
    row = _row(0, text=RAW_ARTICLE)
    output = tmp_path / "wikinews.jsonl"

    assert _run(output, [row], FixedAgent(_normalized_marked(normalized))) == 0

    assert not _rejected_path(output).exists() or _rejected_path(output).read_text(encoding="utf-8") == ""
    (record,) = _records(output)
    assert record["article_id"] == row["url"]
    assert record["generated_text"] == '<m c="1">Bob Smith</m>' + normalized[len("Bob Smith") :]
    assert re.sub(r"</?m[^>]*>", "", record["generated_text"]) == normalized
    meta = _meta(output)
    assert meta["written"] == 1
    assert meta["rejected"] == {r: 0 for r in REASONS}

    (doc,) = read_jsonl(output)
    assert doc.text == normalized
    assert {frozenset(c) for c in doc.clusters} == {frozenset({(0, 9)})}


def test_changed_word_is_still_a_text_mismatch_after_normalization(tmp_path: Path):
    from lang3s.core.normalizers import normalize_text

    normalized = normalize_text(RAW_ARTICLE)
    changed = _normalized_marked(normalized).replace("won.", "lost.")
    assert changed != _normalized_marked(normalized)
    row = _row(0, text=RAW_ARTICLE)
    output = tmp_path / "wikinews.jsonl"
    agent = FixedAgent(changed)

    _run(output, [row], agent)

    assert len(agent.prompts) == 1
    assert not output.exists() or _records(output) == []
    rejected = [json.loads(line) for line in _rejected_path(output).read_text(encoding="utf-8").splitlines()]
    assert [(r["article_id"], r["reason"]) for r in rejected] == [(row["url"], "text_mismatch")]
    assert _meta(output)["rejected"]["text_mismatch"] == 1


def test_max_chars_applies_to_the_normalized_length(tmp_path: Path):
    from lang3s.core.normalizers import normalize_text

    padded = "Bob" + " \n\xa0\t" * 10 + "ran home." + "\n" * 20
    still_long = "Bob ran home and then he " + "slept " * 10
    assert len(padded) > 30 >= len(normalize_text(padded))
    assert len(normalize_text(still_long)) > 30
    rows = [_row(0, text=padded), _row(1, text=still_long)]
    agent = FixedAgent(normalize_text(padded))
    output = tmp_path / "wikinews.jsonl"

    _run(output, rows, agent, "--max-chars", "30")

    assert len(agent.prompts) == 1
    assert normalize_text(padded) in agent.prompts[0]
    assert [r["article_id"] for r in _records(output)] == [rows[0]["url"]]
    meta = _meta(output)
    assert meta["too_long"] == 1
    assert meta["written"] == 1


# --- AC1: metadata -----------------------------------------------------------------------------------------------


def test_meta_records_source_license_seed_and_every_count(tmp_path: Path, model_name: str):
    conflict_text, conflict_marked = REJECTED_CASES["type_conflict"]
    mismatch_text, mismatch_marked = REJECTED_CASES["text_mismatch"]
    long_text = "Long story. " * 30
    rows = [
        _row(0),
        _row(1),
        _row(2, text=conflict_text),
        _row(3, text=mismatch_text),
        _row(4, text=long_text),
        _row(5, title=_row(0)["title"]),
    ]
    responses = {
        rows[0]["text"]: _marked(rows[0]),
        rows[1]["text"]: _marked(rows[1]),
        conflict_text: conflict_marked,
        mismatch_text: mismatch_marked,
    }
    output = tmp_path / "wikinews.jsonl"

    assert _run(output, rows, FakeAgent(responses), "--max-chars", "200") == 0

    meta = _meta(output)
    assert meta["dataset"] == "izumi-lab/wikinews-en-20230728"
    assert meta["revision"] == "682cb1079b7b726cdb337275b2343043d10f9fd6"
    assert meta["dump_date"] == "2023-07-28"
    assert meta["license"] == "CC BY 2.5"
    assert meta["seed"] == 0
    assert meta["sample_rate"] == 1.0
    assert meta["model"] == model_name
    assert meta["articles"] == 6
    assert meta["duplicates"] == 1
    assert meta["too_long"] == 1
    assert meta["already_done"] == 0
    assert meta["written"] == 2
    assert meta["rejected"] == {"text_mismatch": 1, "unbalanced": 0, "overlap": 0, "type_conflict": 1}
    assert meta["total_records"] == 2


def test_meta_records_sampling_seed_rate_and_sampled_count(tmp_path: Path):
    from lang3s.training.coref.build_wiki_bio_corpus import is_sampled

    rows = [_row(i, title=f"Wikinews headline number {i}") for i in range(40)]
    # Make every text unique, since _row repeats names and cities.
    for i, row in enumerate(rows):
        row["text"] = f"Article body {i:03d} with no mentions."
    expected = [row for row in rows if is_sampled(row["title"], 7, 0.5)]
    agent = FakeAgent({row["text"]: row["text"] for row in rows})
    output = tmp_path / "wikinews.jsonl"

    _run(output, rows, agent, "--sample-rate", "0.5", "--seed", "7")

    meta = _meta(output)
    assert meta["seed"] == 7
    assert meta["sample_rate"] == 0.5
    assert meta["articles"] == 40
    assert meta["sampled"] == len(expected)
    assert meta["written"] == len(expected)
    assert [r["article_id"] for r in _records(output)] == [row["url"] for row in expected]
    assert 0 < len(expected) < 40


def test_meta_is_written_atomically_with_os_replace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    real_replace = os.replace
    calls: list[tuple[str, str]] = []

    def replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        calls.append((str(src), str(dst)))
        real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    rows = [_row(0)]
    output = tmp_path / "wikinews.jsonl"
    _run(output, rows, _agent_for(rows))

    meta_targets = [dst for _, dst in calls if Path(dst) == _meta_path(output)]
    assert meta_targets
    assert not list(tmp_path.glob("*.tmp")), "temporary meta file left behind"


def test_meta_is_written_for_an_empty_source(tmp_path: Path):
    output = tmp_path / "wikinews.jsonl"
    agent = FakeAgent({})
    assert _run(output, [], agent) == 0
    meta = _meta(output)
    assert meta["articles"] == 0
    assert meta["written"] == 0
    assert meta["total_records"] == 0
    assert agent.prompts == []


# --- defaults: lazy loader and agent -----------------------------------------------------------------------------


def test_main_defaults_to_load_articles_and_get_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import lang3s.ml.agent as agent_module

    mod = _mod()
    rows = [_row(0), _row(1)]
    fake = _agent_for(rows)
    agent_calls: list[dict[str, Any]] = []

    def get_agent(*args: Any, **kwargs: Any) -> FakeAgent:
        agent_calls.append(kwargs)
        return fake

    monkeypatch.setattr(mod, "load_articles", lambda *a, **k: iter(rows))
    monkeypatch.setattr(agent_module, "get_agent", get_agent)
    output = tmp_path / "wikinews.jsonl"

    assert mod.main(["--output", str(output)]) == 0

    assert len(agent_calls) == 1
    assert agent_calls[0].get("output_type") is mod.CorefAnnotation
    assert len(_records(output)) == 2


# --- AC1: load_articles reads the pinned dataset revision --------------------------------------------------------


def _fake_datasets(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, str]]) -> list[tuple[tuple, dict]]:
    """Install a fake ``datasets`` module whose ``load_dataset`` records its call and returns ``rows``."""
    calls: list[tuple[tuple, dict]] = []

    def load_dataset(*args: Any, **kwargs: Any) -> Iterator[dict[str, str]]:
        calls.append((args, kwargs))
        return iter(rows)

    fake = ModuleType("datasets")
    fake.load_dataset = load_dataset  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "datasets", fake)
    return calls


def test_load_articles_loads_the_pinned_dataset_revision_train_split(monkeypatch: pytest.MonkeyPatch):
    mod = _mod()
    calls = _fake_datasets(monkeypatch, [_row(0)])

    list(mod.load_articles())

    assert len(calls) == 1
    args, kwargs = calls[0]
    dataset = args[0] if args else kwargs.get("path")
    assert dataset == mod.DATASET_NAME
    assert kwargs.get("revision") == mod.DATASET_REVISION
    split = kwargs["split"] if "split" in kwargs else (args[2] if len(args) > 2 else None)
    assert split == "train"


def test_load_articles_yields_the_rows_the_dataset_returns(monkeypatch: pytest.MonkeyPatch):
    mod = _mod()
    rows = [_row(0), _row(1), _row(2)]
    _fake_datasets(monkeypatch, rows)

    assert list(mod.load_articles()) == rows


# --- argument validation before loading --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        ["--sample-rate", "0"],
        ["--sample-rate", "-0.1"],
        ["--sample-rate", "1.5"],
        ["--sample-rate", "nan"],
        ["--sample-rate", "abc"],
        ["--seed", "x"],
        ["--seed", "1.5"],
        ["--limit", "0"],
        ["--limit", "-1"],
        ["--limit", "two"],
        ["--max-chars", "0"],
        ["--max-chars", "-5"],
        ["--max-chars", "many"],
    ],
    ids=lambda extra: " ".join(extra),
)
def test_bad_arguments_exit_before_loading_or_creating_the_agent(
    tmp_path: Path, extra: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    no_defaults = _no_defaults(monkeypatch)
    output = tmp_path / "wikinews.jsonl"
    with pytest.raises(SystemExit) as exc:
        _mod().main(["--output", str(output), *extra])
    assert exc.value.code not in (0, None)
    assert no_defaults == []
    assert extra[0] in capsys.readouterr().err
    assert not output.exists()


def test_output_is_required(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    no_defaults = _no_defaults(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        _mod().main([])
    assert exc.value.code not in (0, None)
    assert no_defaults == []
    assert "--output" in capsys.readouterr().err


@pytest.mark.parametrize("rate", ["1", "1.0", "0.25"])
def test_valid_sample_rates_are_accepted(tmp_path: Path, rate: str):
    output = tmp_path / "wikinews.jsonl"
    assert _run(output, [], FakeAgent({}), "--sample-rate", rate) == 0
    assert _meta(output)["sample_rate"] == float(rate)


# --- AC5: no heavy imports at module import, declared dependencies, module entry ---------------------------------


def test_importing_the_module_does_not_import_datasets_or_pydantic_ai(tmp_path: Path):
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    env["HF_DATASETS_OFFLINE"] = "1"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HOME"] = str(tmp_path / "hf-home-does-not-exist")
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys, {MODULE}; print('datasets' in sys.modules, 'pydantic_ai' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    assert proc.stdout.strip().splitlines()[-1] == "False False"


def test_agent_and_dataset_dependencies_are_declared():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    names = {re.split(r"[\s;\[<>=~!]", dep, maxsplit=1)[0] for dep in project["dependencies"]}
    assert {"datasets", "lang3s-ml", "lang3s-core", "pydantic"} <= names


@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_module_runs_as_main_and_lists_every_flag(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.setattr(sys, "argv", ["build_wikinews_coref", "--help"])

    with pytest.raises(SystemExit) as exc:
        runpy.run_module(MODULE, run_name="__main__")

    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--output", "--sample-rate", "--seed", "--limit", "--max-chars"):
        assert flag in out
