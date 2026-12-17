"""Story 125 (AC1, AC5): coreference corpus readers.

``lang3s.training.coref.coref_corpora`` reads OntoGUM 3-column ``.conll``, WikiCoref CoNLL-2012
``.v4_gold_conll`` and inline-tagged JSONL into ``CorefDocument(doc_id, source, text, clusters)``, where spans are
end-exclusive character offsets into ``text``, clusters are ordered by their first mention and the spans inside a
cluster are sorted. Masked documents and ``c="COREF_ID"`` placeholder records are skipped and counted in the log.

All fixtures are tiny files written to ``tmp_path``; no real corpus is read. The module under test is imported in
each test, so its absence fails the tests here without breaking collection elsewhere.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest


def _corpora() -> Any:
    import lang3s.training.coref.coref_corpora as corpora

    return corpora


def _span(text: str, phrase: str, occurrence: int = 1) -> tuple[int, int]:
    """End-exclusive char span of the ``occurrence``-th (1-based) ``phrase`` in ``text``."""
    start = -1
    for _ in range(occurrence):
        start = text.index(phrase, start + 1)
    return start, start + len(phrase)


def _cluster_texts(doc: Any) -> list[list[str]]:
    return [[doc.text[s:e] for s, e in cluster] for cluster in doc.clusters]


def _skip_logged(caplog: pytest.LogCaptureFixture, count: int) -> bool:
    pattern = re.compile(rf"\b{count}\b")
    return any("skip" in r.getMessage().lower() and pattern.search(r.getMessage()) for r in caplog.records)


# --------------------------------------------------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------------------------------------------------

# Two sentences (the index resets to 0), a multi-token mention, a nested mention inside a longer one, a cell that
# opens one mention and closes two, and a singleton.
ONTOGUM = """\
# newdoc id = GUM_news_band
# sent_id = 1
0\tAlice\t(1
1\tSmith\t1)
2\tmet\t_
3\tthe\t(2
4\tleader\t_
5\tof\t_
6\tthe\t(3
7\tband\t3)|2)
8\t.\t_
# sent_id = 2
0\tShe\t(1)
1\tthanked\t_
2\tthe\t(3
3\tband\t3)
4\ton\t_
5\tMonday\t(4)
6\t.\t_
"""
ONTOGUM_TEXT = "Alice Smith met the leader of the band .\nShe thanked the band on Monday ."

ONTOGUM_MASKED = """\
# newdoc id = GUM_reddit_masked
0\t___\t(1
1\t___\t1)
2\t___\t_
0\t___\t(1)
1\t_\t_
"""

WIKICOREF = """\
#begin document (wb/FedEx); part 000
wb/FedEx\t0\t0\tFedEx\tNNP\t(TOP(S(NP*\t-\t-\t-\t-\t*\t(0
wb/FedEx\t0\t1\tCorporation\tNNP\t*)\t-\t-\t-\t-\t*\t0)
wb/FedEx\t0\t2\tis\tVBZ\t(VP*\tbe\t-\t-\t-\t*\t-
wb/FedEx\t0\t3\ta\tDT\t(NP*\t-\t-\t-\t-\t*\t(1
wb/FedEx\t0\t4\tcompany\tNN\t*))\t-\t-\t-\t-\t*\t1)
wb/FedEx\t0\t5\t.\t.\t*))\t-\t-\t-\t-\t*\t-

wb/FedEx\t0\t0\tIt\tPRP\t(TOP(S(NP*)\t-\t-\t-\t-\t*\t(0)
wb/FedEx\t0\t1\tgrew\tVBD\t(VP*)\tgrow\t-\t-\t-\t*\t-
wb/FedEx\t0\t2\t.\t.\t*))\t-\t-\t-\t-\t*\t-

#end document
#begin document (wb/FedEx); part 001
wb/FedEx\t1\t0\tMemphis\tNNP\t(TOP(S(NP*)\t-\t-\t-\t-\t*\t(5)
wb/FedEx\t1\t1\thosts\tVBZ\t(VP*\thost\t-\t-\t-\t*\t-
wb/FedEx\t1\t2\tit\tPRP\t(NP*)\t-\t-\t-\t-\t*\t(6)
wb/FedEx\t1\t3\t.\t.\t*))\t-\t-\t-\t-\t*\t-

#end document
"""


def _jsonl_lines() -> list[dict[str, Any]]:
    return [
        {
            "generated_text": (
                '<m c="1">Alice</m> met <m c="2">the leader of <m c="3">the band</m></m>. '
                '<m c="1">She</m> smiled at <m c="3">the band</m>.'
            ),
            "model": "fixture",
        },
        {"generated_text": '<m c="COREF_ID">Bob</m> left.'},
        {"generated_text": '<m c="a">Carol</m> and <m c="b">Dan</m> met. <m c="b">He</m> waved.'},
        {"generated_text": '<m c="x">Erin</m> saw <m c="COREF_ID">Frank</m>.'},
    ]


def _write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    return _write(path, "".join(json.dumps(r) + "\n" for r in records))


# --------------------------------------------------------------------------------------------------------------------
# CorefDocument
# --------------------------------------------------------------------------------------------------------------------


def test_coref_document_is_a_frozen_dataclass_with_the_agreed_fields():
    corpora = _corpora()
    doc = corpora.CorefDocument(doc_id="d", source="jsonl", text="Hi", clusters=[[(0, 2)]])

    assert [f.name for f in dataclasses.fields(doc)] == ["doc_id", "source", "text", "clusters"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        doc.text = "changed"  # type: ignore[misc]


# --------------------------------------------------------------------------------------------------------------------
# OntoGUM
# --------------------------------------------------------------------------------------------------------------------


def test_read_ontogum_builds_text_from_tokens_and_sentences(tmp_path: Path):
    docs = _corpora().read_ontogum(_write(tmp_path / "GUM_news_band.conll", ONTOGUM))

    assert len(docs) == 1
    doc = docs[0]
    assert doc.doc_id == "GUM_news_band"
    assert doc.source == "ontogum"
    assert doc.text == ONTOGUM_TEXT


def test_read_ontogum_clusters_have_nested_multi_token_and_singleton_mentions(tmp_path: Path):
    doc = _corpora().read_ontogum(_write(tmp_path / "GUM_news_band.conll", ONTOGUM))[0]
    t = ONTOGUM_TEXT

    assert doc.clusters == [
        [_span(t, "Alice Smith"), _span(t, "She")],
        [_span(t, "the leader of the band")],
        [_span(t, "the band"), _span(t, "the band", 2)],
        [_span(t, "Monday")],
    ]
    assert _cluster_texts(doc) == [
        ["Alice Smith", "She"],
        ["the leader of the band"],
        ["the band", "the band"],
        ["Monday"],
    ]


def test_read_ontogum_skips_a_masked_document_and_logs_the_count(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    path = _write(tmp_path / "GUM_reddit_masked.conll", ONTOGUM_MASKED)

    with caplog.at_level(logging.DEBUG):
        docs = _corpora().read_ontogum(path)

    assert docs == []
    assert _skip_logged(caplog, 1), [r.getMessage() for r in caplog.records]


def test_read_ontogum_does_not_log_skips_for_an_unmasked_document(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.DEBUG):
        docs = _corpora().read_ontogum(_write(tmp_path / "GUM_news_band.conll", ONTOGUM))

    assert len(docs) == 1
    assert not any(
        "skip" in r.getMessage().lower() and re.search(r"\b[1-9]\d*\b", r.getMessage()) for r in caplog.records
    )


# --------------------------------------------------------------------------------------------------------------------
# WikiCoref (CoNLL-2012)
# --------------------------------------------------------------------------------------------------------------------


def test_read_wikicoref_reads_each_document_part(tmp_path: Path):
    docs = _corpora().read_wikicoref(_write(tmp_path / "FedEx.v4_gold_conll", WIKICOREF))

    assert [d.doc_id for d in docs] == ["wb/FedEx", "wb/FedEx:001"]
    assert {d.source for d in docs} == {"wikicoref"}


def test_read_wikicoref_text_and_clusters(tmp_path: Path):
    first, second = _corpora().read_wikicoref(_write(tmp_path / "FedEx.v4_gold_conll", WIKICOREF))

    assert first.text == "FedEx Corporation is a company .\nIt grew ."
    assert first.clusters == [
        [_span(first.text, "FedEx Corporation"), _span(first.text, "It")],
        [_span(first.text, "a company")],
    ]
    assert second.text == "Memphis hosts it ."
    assert _cluster_texts(second) == [["Memphis"], ["it"]]


# --------------------------------------------------------------------------------------------------------------------
# JSONL with inline <m c="..."> tags
# --------------------------------------------------------------------------------------------------------------------


def test_read_jsonl_strips_tags_and_keeps_everything_else(tmp_path: Path):
    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "wikinews.jsonl", _jsonl_lines()))

    assert [d.text for d in docs] == [
        "Alice met the leader of the band. She smiled at the band.",
        "Carol and Dan met. He waved.",
    ]
    assert {d.source for d in docs} == {"jsonl"}


def test_read_jsonl_doc_ids_use_the_one_based_line_number(tmp_path: Path):
    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "wikinews.jsonl", _jsonl_lines()))

    assert [d.doc_id for d in docs] == ["wikinews:1", "wikinews:3"]


def test_read_jsonl_clusters_follow_c_values_with_nested_tags(tmp_path: Path):
    first, second = _corpora().read_jsonl(_write_jsonl(tmp_path / "wikinews.jsonl", _jsonl_lines()))
    t = first.text

    assert first.clusters == [
        [_span(t, "Alice"), _span(t, "She")],
        [_span(t, "the leader of the band")],
        [_span(t, "the band"), _span(t, "the band", 2)],
    ]
    assert _cluster_texts(second) == [["Carol"], ["Dan", "He"]]


def test_read_jsonl_skips_placeholder_records_and_logs_the_count(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    path = _write_jsonl(tmp_path / "wikinews.jsonl", _jsonl_lines())

    with caplog.at_level(logging.DEBUG):
        docs = _corpora().read_jsonl(path)

    assert all("COREF_ID" not in d.text for d in docs)
    assert len(docs) == 2
    assert _skip_logged(caplog, 2), [r.getMessage() for r in caplog.records]


def test_read_jsonl_cluster_ids_are_not_shared_across_records(tmp_path: Path):
    records = [
        {"generated_text": '<m c="1">Ann</m> ran.'},
        {"generated_text": '<m c="1">Ben</m> ran.'},
    ]
    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "ids.jsonl", records))

    assert [_cluster_texts(d) for d in docs] == [[["Ann"]], [["Ben"]]]


# --------------------------------------------------------------------------------------------------------------------
# read_corpus dispatch
# --------------------------------------------------------------------------------------------------------------------


def test_read_corpus_dispatches_by_extension(tmp_path: Path):
    corpora = _corpora()

    ontogum = corpora.read_corpus(_write(tmp_path / "GUM_news_band.conll", ONTOGUM))
    wikicoref = corpora.read_corpus(_write(tmp_path / "FedEx.v4_gold_conll", WIKICOREF))
    jsonl = corpora.read_corpus(_write_jsonl(tmp_path / "wikinews.jsonl", _jsonl_lines()))

    assert [d.source for d in ontogum] == ["ontogum"]
    assert [d.source for d in wikicoref] == ["wikicoref", "wikicoref"]
    assert [d.source for d in jsonl] == ["jsonl", "jsonl"]
    assert ontogum == corpora.read_ontogum(tmp_path / "GUM_news_band.conll")
    assert wikicoref == corpora.read_wikicoref(tmp_path / "FedEx.v4_gold_conll")
    assert jsonl == corpora.read_jsonl(tmp_path / "wikinews.jsonl")


# --------------------------------------------------------------------------------------------------------------------
# Story 127 (AC4): JSONL documents take their source name from the record's "source" field
# --------------------------------------------------------------------------------------------------------------------


def test_read_jsonl_takes_the_source_from_the_record(tmp_path: Path):
    records = [
        {"generated_text": '<m c="1">Ann</m> ran. <m c="1">Ann</m> won.', "source": "wikinews"},
        {"generated_text": '<m c="1">Ben</m> ran.', "source": "other_corpus"},
    ]

    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "mixed.jsonl", records))

    assert [d.source for d in docs] == ["wikinews", "other_corpus"]


def test_read_corpus_reports_wikinews_for_wikinews_records(tmp_path: Path):
    records = [{"generated_text": '<m c="1">Ann</m> ran.', "source": "wikinews", "model": "fixture"}]

    docs = _corpora().read_corpus(_write_jsonl(tmp_path / "news.jsonl", records))

    assert [d.source for d in docs] == ["wikinews"]


@pytest.mark.parametrize(
    "extra",
    [{}, {"source": ""}, {"source": None}, {"source": 7}, {"source": ["wikinews"]}, {"source": {"name": "wikinews"}}],
    ids=["missing", "empty", "null", "int", "list", "dict"],
)
def test_read_jsonl_falls_back_to_jsonl_without_a_usable_source(tmp_path: Path, extra: dict[str, Any]):
    records = [{"generated_text": '<m c="1">Ann</m> ran.', **extra}]

    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "fallback.jsonl", records))

    assert [d.source for d in docs] == ["jsonl"]


def test_read_jsonl_source_is_per_record(tmp_path: Path):
    records = [
        {"generated_text": '<m c="1">Ann</m> ran.', "source": "wikinews"},
        {"generated_text": '<m c="1">Ben</m> ran.'},
        {"generated_text": '<m c="1">Cal</m> ran.', "source": ""},
    ]

    docs = _corpora().read_jsonl(_write_jsonl(tmp_path / "per_record.jsonl", records))

    assert [d.source for d in docs] == ["wikinews", "jsonl", "jsonl"]
