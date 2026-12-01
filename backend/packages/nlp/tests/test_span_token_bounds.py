"""Story 039: token lookups for span end offsets snap backward over whitespace.

Covers the `Text.get_token_for_char_offset(..., snap=...)` option, its use in `Text.find()`, and its use in
`NamedEntityRecognition.process` for entity end offsets. Documents are hand-built; no model is loaded.
"""

from typing import Any

import pytest

from lang3s.nlp.pipeline.ner import NamedEntityRecognition
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata, Text


def make_text_doc(content: str) -> Document:
    """Build a document with one sentence and whitespace-delimited tokens carrying char offsets."""
    doc = Document.create_text_document(document_id="doc-039", document_title="Span bounds", text_content=content)
    words = content.split()
    doc.text.add_annotation(
        content=content,
        start=0,
        end=len(words),
        sentence_index=0,
        type_=AnnotationTypes.SENTENCE,
        value="sentence",
        source="test",
    )
    cursor = 0
    for index, word in enumerate(words):
        start_char = content.index(word, cursor)
        end_char = start_char + len(word)
        cursor = end_char
        doc.text.add_annotation(
            content=word,
            start=index,
            end=index + 1,
            sentence_index=0,
            type_=AnnotationTypes.TOKEN,
            value=word,
            source="test",
            metadata_json={Metadata.START_CHAR: start_char, Metadata.END_CHAR: end_char},
        )
    return doc


# "I love New York City"
#  0 2    7   11   16
SENTENCE = "I love New York City"


# --- AC1: backward snap lookup on Text -------------------------------------------------------------------------


def test_backward_snap_on_inter_token_whitespace_returns_preceding_token():
    # AC1: whitespace between "York" (11-15) and "City" (16-20) snaps back to "York".
    doc = make_text_doc(SENTENCE)
    token = doc.text.get_token_for_char_offset(15, snap="backward")
    assert token.content == "York"
    assert token.start == 3


def test_backward_snap_inside_token_returns_that_token():
    # AC1: an offset inside a token resolves to that token for both snap directions.
    doc = make_text_doc(SENTENCE)
    for offset in (7, 8, 9):
        assert doc.text.get_token_for_char_offset(offset, snap="backward").content == "New"
        assert doc.text.get_token_for_char_offset(offset, snap="forward").content == "New"


def test_backward_snap_on_whitespace_before_first_token_returns_first_token():
    # AC1: leading whitespace has no preceding token, so backward snap falls back to the first token.
    doc = make_text_doc("  Hello world")
    assert doc.text.get_token_for_char_offset(0, snap="backward").content == "Hello"
    assert doc.text.get_token_for_char_offset(1, snap="backward").content == "Hello"


def test_backward_snap_on_trailing_whitespace_returns_last_token():
    # AC1: whitespace after the last token snaps back to the last token.
    doc = make_text_doc("Hello world  ")
    assert doc.text.get_token_for_char_offset(12, snap="backward").content == "world"


def test_backward_snap_over_multiple_spaces_returns_preceding_token():
    # AC1: any offset in a run of spaces snaps back to the token before the run.
    doc = make_text_doc("Hello    world")
    for offset in (5, 6, 7, 8):
        assert doc.text.get_token_for_char_offset(offset, snap="backward").content == "Hello"


def test_snap_is_keyword_only():
    # AC1 (design): `snap` is keyword-only.
    doc = make_text_doc(SENTENCE)
    with pytest.raises(TypeError):
        doc.text.get_token_for_char_offset(15, "backward")  # pyright: ignore[reportCallIssue]


def test_backward_snap_out_of_bounds_raises_value_error():
    # AC1 (design): out-of-bounds errors are unchanged for backward snap.
    doc = make_text_doc(SENTENCE)
    with pytest.raises(ValueError):
        doc.text.get_token_for_char_offset(-1, snap="backward")
    with pytest.raises(ValueError):
        doc.text.get_token_for_char_offset(len(SENTENCE), snap="backward")


def test_backward_snap_without_tokens_raises_value_error():
    # AC1 (design): empty-token errors are unchanged for backward snap.
    doc = Document.create_text_document(document_id="doc-empty", document_title="Empty", text_content="abc")
    with pytest.raises(ValueError):
        doc.text.get_token_for_char_offset(0, snap="backward")


def test_find_uses_backward_snap_for_end_offset(monkeypatch: pytest.MonkeyPatch):
    # AC1: `find()` looks up the end offset with snap="backward" and the start with forward snap.
    doc = make_text_doc(SENTENCE)
    calls: list[tuple[int, dict[str, Any]]] = []
    original = Text.get_token_for_char_offset

    def spy(self: Text, char_offset: int, **kwargs: Any):
        calls.append((char_offset, kwargs))
        return original(self, char_offset, **kwargs)

    monkeypatch.setattr(Text, "get_token_for_char_offset", spy)
    doc.text.find("New York ")

    assert (15, {"snap": "backward"}) in calls
    start_calls = [kwargs for offset, kwargs in calls if offset == 7]
    assert start_calls
    assert all(kwargs.get("snap", "forward") == "forward" for kwargs in start_calls)


# --- AC2: spans ending on whitespace never include the next token -----------------------------------------------


def test_find_trailing_space_covers_only_matched_tokens():
    # AC2: "New York " in "I love New York City" covers "New York" only.
    doc = make_text_doc(SENTENCE)
    span = doc.text.find("New York ")
    assert span is not None
    assert span.content == "New York"
    assert (span.start, span.end) == (2, 4)


def test_find_trailing_space_single_word_excludes_next_token():
    # AC2: "love " ends on whitespace and must not pull in "New".
    doc = make_text_doc(SENTENCE)
    span = doc.text.find("love ")
    assert span is not None
    assert span.content == "love"
    assert (span.start, span.end) == (1, 2)


def test_find_without_trailing_space_is_unchanged():
    # AC2 regression: a match ending inside a token keeps that token.
    doc = make_text_doc(SENTENCE)
    span = doc.text.find("York City")
    assert span is not None
    assert span.content == "York City"
    assert (span.start, span.end) == (3, 5)


def test_find_whitespace_only_match_returns_none():
    # AC2 (design): a whitespace-only match resolves to an end token before its start token, so no span.
    doc = make_text_doc(SENTENCE)
    assert doc.text.find(" ") is None


def _ner_with_entities(entities: list[dict[str, Any]]) -> NamedEntityRecognition:
    """Build a NamedEntityRecognition without loading GLiNER, returning fixed entities."""
    ner = object.__new__(NamedEntityRecognition)
    ner._person_titles = set()  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    ner._source = "ner@test-model"  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]

    def fake_batch(docs: list[str]) -> list[list[dict[str, Any]]]:
        return [[dict(e) for e in entities] for _ in docs]

    ner._process_batch = fake_batch  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return ner


def test_ner_entity_ending_on_whitespace_excludes_next_token():
    # AC1/AC2: an NER entity whose end lands just after a trailing space covers only "New York".
    doc = make_text_doc(SENTENCE)
    ner = _ner_with_entities([{"id": 0, "text": "New York ", "start": 7, "end": 16, "label": "Location", "score": 0.9}])
    ner.process([doc])

    entities = doc.text.annotations_of_type(AnnotationTypes.ENTITY)
    assert len(entities) == 1
    entity = entities[0]
    assert entity.content == "New York"
    assert (entity.start, entity.end) == (2, 4)
    assert entity.value == "Location"


def test_ner_entity_without_trailing_space_is_unchanged():
    # AC2 regression: an NER entity ending inside a token keeps its tokens.
    doc = make_text_doc(SENTENCE)
    ner = _ner_with_entities([{"id": 0, "text": "New York City", "start": 7, "end": 20, "label": "City", "score": 0.9}])
    ner.process([doc])

    entities = doc.text.annotations_of_type(AnnotationTypes.ENTITY)
    assert len(entities) == 1
    assert entities[0].content == "New York City"
    assert (entities[0].start, entities[0].end) == (2, 5)


def test_ner_whitespace_only_entity_is_skipped():
    # AC2 (design): an entity covering only whitespace resolves end before start and is skipped.
    doc = make_text_doc(SENTENCE)
    ner = _ner_with_entities([{"id": 0, "text": " ", "start": 15, "end": 16, "label": "Location", "score": 0.5}])
    ner.process([doc])

    assert doc.text.annotations_of_type(AnnotationTypes.ENTITY) == []


def test_ner_uses_backward_snap_for_end_offset(monkeypatch: pytest.MonkeyPatch):
    # AC1: `pipeline/ner.py` looks up entity end offsets with snap="backward".
    doc = make_text_doc(SENTENCE)
    calls: list[tuple[int, dict[str, Any]]] = []
    original = Text.get_token_for_char_offset

    def spy(self: Text, char_offset: int, **kwargs: Any):
        calls.append((char_offset, kwargs))
        return original(self, char_offset, **kwargs)

    monkeypatch.setattr(Text, "get_token_for_char_offset", spy)
    ner = _ner_with_entities([{"id": 0, "text": "New York", "start": 7, "end": 15, "label": "City", "score": 0.9}])
    ner.process([doc])

    assert (14, {"snap": "backward"}) in calls
    start_calls = [kwargs for offset, kwargs in calls if offset == 7]
    assert start_calls
    assert all(kwargs.get("snap", "forward") == "forward" for kwargs in start_calls)


# --- AC3: start offsets on whitespace still snap forward --------------------------------------------------------


def test_forward_snap_is_default_on_whitespace():
    # AC3: without `snap`, whitespace snaps forward to the next token as before.
    doc = make_text_doc(SENTENCE)
    assert doc.text.get_token_for_char_offset(15).content == "City"
    assert doc.text.get_token_for_char_offset(1).content == "love"


def test_explicit_forward_snap_on_whitespace_returns_next_token():
    # AC3: explicit forward snap matches today's behaviour.
    doc = make_text_doc(SENTENCE)
    assert doc.text.get_token_for_char_offset(15, snap="forward").content == "City"
    assert doc.text.get_token_for_char_offset(6, snap="forward").content == "New"


def test_forward_snap_past_last_token_returns_last_token():
    # AC3: trailing whitespace after the last token still resolves to the last token when snapping forward.
    doc = make_text_doc("Hello world  ")
    assert doc.text.get_token_for_char_offset(12).content == "world"
    assert doc.text.get_token_for_char_offset(12, snap="forward").content == "world"


def test_find_leading_space_snaps_start_forward():
    # AC3: " New York" starts on whitespace, which snaps forward to "New"; the span is "New York".
    doc = make_text_doc(SENTENCE)
    span = doc.text.find(" New York")
    assert span is not None
    assert span.content == "New York"
    assert (span.start, span.end) == (2, 4)


def test_find_leading_and_trailing_space_covers_only_inner_tokens():
    # AC2/AC3: " New York " snaps the start forward and the end backward.
    doc = make_text_doc(SENTENCE)
    span = doc.text.find(" New York ")
    assert span is not None
    assert span.content == "New York"
    assert (span.start, span.end) == (2, 4)


def test_ner_entity_starting_on_whitespace_snaps_forward():
    # AC3: an NER entity whose start lands on whitespace begins at the next token.
    doc = make_text_doc(SENTENCE)
    ner = _ner_with_entities([{"id": 0, "text": " New York", "start": 6, "end": 15, "label": "City", "score": 0.9}])
    ner.process([doc])

    entities = doc.text.annotations_of_type(AnnotationTypes.ENTITY)
    assert len(entities) == 1
    assert entities[0].content == "New York"
    assert (entities[0].start, entities[0].end) == (2, 4)


# --- Review follow-ups: document-edge whitespace, multi-space runs, forward snap at the start, tabs and newlines --


def test_find_whitespace_only_match_before_first_token_returns_none():
    # AC2: leading whitespace ends before "Hello", so the match must not pull in "Hello".
    doc = make_text_doc("  Hello world")
    assert doc.text.find(" ") is None
    assert doc.text.find("  ") is None


def test_find_whitespace_only_match_after_last_token_returns_none():
    # AC2: trailing whitespace after "world" (6-11) covers no token, so there is no span.
    doc = make_text_doc("Hello world  ")
    assert doc.text.find("  ") is None
    assert doc.text.find(" ", start=11) is None


def test_ner_whitespace_only_entity_before_first_token_is_skipped():
    # AC2: an entity covering only the leading whitespace adds no annotation.
    doc = make_text_doc("  Hello world")
    ner = _ner_with_entities([{"id": 0, "text": "  ", "start": 0, "end": 2, "label": "Location", "score": 0.5}])
    ner.process([doc])

    assert doc.text.annotations_of_type(AnnotationTypes.ENTITY) == []


def test_ner_whitespace_only_entity_after_last_token_is_skipped():
    # AC2: an entity covering only the trailing whitespace adds no annotation.
    doc = make_text_doc("Hello world  ")
    ner = _ner_with_entities([{"id": 0, "text": "  ", "start": 11, "end": 13, "label": "Location", "score": 0.5}])
    ner.process([doc])

    assert doc.text.annotations_of_type(AnnotationTypes.ENTITY) == []


# "Hello   world": "Hello" 0-5, spaces 5-8, "world" 8-13
MULTI_SPACE = "Hello   world"


def test_find_trailing_multi_space_run_covers_only_preceding_token():
    # AC2: a match ending after a run of spaces covers "Hello" only.
    doc = make_text_doc(MULTI_SPACE)
    span = doc.text.find("Hello   ")
    assert span is not None
    assert span.content == "Hello"
    assert (span.start, span.end) == (0, 1)


def test_find_multi_space_only_match_returns_none():
    # AC2: a run of inter-token spaces covers no token.
    doc = make_text_doc(MULTI_SPACE)
    assert doc.text.find("   ") is None


def test_ner_entity_ending_after_multi_space_run_covers_only_preceding_token():
    # AC1/AC2: an NER entity "Hello   " ends after several spaces and covers "Hello" only.
    doc = make_text_doc(MULTI_SPACE)
    ner = _ner_with_entities([{"id": 0, "text": "Hello   ", "start": 0, "end": 8, "label": "Person", "score": 0.9}])
    ner.process([doc])

    entities = doc.text.annotations_of_type(AnnotationTypes.ENTITY)
    assert len(entities) == 1
    assert entities[0].content == "Hello"
    assert (entities[0].start, entities[0].end) == (0, 1)


def test_ner_entity_with_leading_and_trailing_space_covers_only_inner_tokens():
    # AC2/AC3: " New York " (6-16) snaps the start forward and the end backward.
    doc = make_text_doc(SENTENCE)
    ner = _ner_with_entities([{"id": 0, "text": " New York ", "start": 6, "end": 16, "label": "City", "score": 0.9}])
    ner.process([doc])

    entities = doc.text.annotations_of_type(AnnotationTypes.ENTITY)
    assert len(entities) == 1
    assert entities[0].content == "New York"
    assert (entities[0].start, entities[0].end) == (2, 4)


def test_forward_snap_on_whitespace_before_first_token_returns_first_token():
    # AC3: leading whitespace snaps forward to the first token, explicitly and by default.
    doc = make_text_doc("  Hello world")
    assert doc.text.get_token_for_char_offset(0, snap="forward").content == "Hello"
    assert doc.text.get_token_for_char_offset(0).content == "Hello"


@pytest.mark.parametrize("gap", ["\n", "\t"])
def test_find_trailing_non_space_whitespace_covers_only_matched_tokens(gap: str):
    # AC2: any inter-token whitespace (newline, tab) ending a match snaps backward, not just a space.
    doc = make_text_doc(f"New York{gap}City")
    span = doc.text.find(f"New York{gap}")
    assert span is not None
    assert span.content == "New York"
    assert (span.start, span.end) == (0, 2)


@pytest.mark.parametrize("gap", ["\n", "\t"])
def test_backward_snap_on_non_space_whitespace_returns_preceding_token(gap: str):
    # AC1: the newline or tab at offset 8 (between "York" 4-8 and "City" 9-13) snaps back to "York".
    doc = make_text_doc(f"New York{gap}City")
    assert doc.text.get_token_for_char_offset(8, snap="backward").content == "York"
