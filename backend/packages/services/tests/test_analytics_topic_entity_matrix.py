"""Tests for ``GET /analytics/topic_entity_matrix`` (story 175).

Topic and KB Parquet files live in ``tmp_path``. No models, GPU, network or database are used.
"""

from collections.abc import Iterable, Mapping, Sequence
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, snapshots
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/topic_entity_matrix"
EMPTY = {"topics": [], "entities": [], "cells": []}

type Sentence = tuple[str, str | None]
"""``(document_id, sentence_id)``."""
type Topic = tuple[int, str | None]
"""``(topic_id, topic_name)``."""
type Assignment = tuple[Sentence, Topic]
type Mention = tuple[str, Sentence, int]
"""``(annotation_id, sentence, kb_entity_id)``."""
type Matrix = dict[str, list[Any]]

NO_SENTENCE: Sentence = ("d1", None)
TRADE: Topic = (1, "Trade")
_numbers = count()


def _assignments(sentences: Mapping[Sentence, Iterable[Topic]]) -> list[Assignment]:
    return [(sentence, topic) for sentence, topics in sentences.items() for topic in topics]


def _in_new_sentences(topic: Topic, number: int) -> list[Assignment]:
    """Assign ``topic`` to ``number`` sentences that nothing else is in."""
    return [((f"t{next(_numbers)}", "s1"), topic) for _ in range(number)]


def _mentions(sentences: Mapping[Sentence, Iterable[int]]) -> list[Mention]:
    """Return one mention, with an annotation id of its own, per KB id listed for each sentence."""
    return [(f"a{next(_numbers)}", sentence, kb_id) for sentence, kb_ids in sentences.items() for kb_id in kb_ids]


def _publish(
    root: Path,
    topics: Sequence[Assignment],
    entities: Mapping[int, str] | Iterable[int],
    *jobs: Sequence[Mention],
    generation: str = "gen-0001",
) -> None:
    """Publish a generation with these topic rows and KB entities, and one mention file per job.

    ``entities`` are ``id: name``, or ids. Without rows of a kind, its files are missing.
    """
    names = entities if isinstance(entities, Mapping) else {kb_id: f"Entity {kb_id}" for kb_id in entities}
    (root / generation / "annotations").mkdir(parents=True)
    generations.write_current(root, generation)
    if topics:
        snapshots.replace_topics_dir(
            root,
            [
                [
                    {"document_id": document, "sentence_id": sentence, "topic_id": topic_id, "topic_name": name}
                    for (document, sentence), (topic_id, name) in topics
                ]
            ],
        )
    if names:
        snapshots.replace_kb_entities_dir(
            root,
            [
                [
                    {"kb_entity_id": kb_id, "canonical_name": name, "ontology_path": "ALL.Entity"}
                    for kb_id, name in names.items()
                ]
            ],
        )
    for number, mentions in enumerate(jobs, start=1):
        snapshots.write_kb_job_mentions(
            root,
            number,
            [
                {"annotation_id": annotation, "document_id": document, "sentence_id": sentence, "kb_entity_id": kb_id}
                for annotation, (document, sentence), kb_id in mentions
            ],
        )


def _client(root: Path, *, authenticated: bool = True) -> TestClient:
    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded(request: Request, exc: CodedException):
        return await global_coded_exception_handler(request, exc)

    app.include_router(analytics_router)
    if authenticated:
        app.dependency_overrides[require_auth] = lambda: USER
    app.dependency_overrides[get_analytics_repository] = lambda: AnalyticsRepository(root)
    return TestClient(app, raise_server_exceptions=False)


def _matrix(root: Path, **sizes: int) -> Matrix:
    response = _client(root).get(URL, params=sizes)
    assert response.status_code == 200, response.text
    return response.json()


def _entity_ids(matrix: Matrix) -> list[int]:
    return [entity["kb_id"] for entity in matrix["entities"]]


def _counts(matrix: Matrix) -> dict[tuple[str, int], int]:
    """Return the cells by topic and entity. Their order is not specified, but no pair may be there twice."""
    counts = {(cell["topic"], cell["kb_id"]): cell["sentence_count"] for cell in matrix["cells"]}
    assert len(counts) == len(matrix["cells"])
    return counts


# ====================================================================================================================
# AC1 and AC4: contract, sizes, authentication and missing files
# ====================================================================================================================
def test_ac1_openapi_registers_analytics_topic_entity_matrix():
    paths = main_app.openapi()["paths"]
    assert URL in paths
    assert paths[URL]["get"]["operationId"] == "analyticsTopicEntityMatrix"


def test_ac1_ac3_returns_both_axes_in_order_and_a_cell_for_each_pair_that_shares_a_sentence(tmp_path: Path):
    climate, health = (2, "Climate"), (3, "Health")
    _publish(
        tmp_path,
        _assignments(
            {
                ("d1", "s1"): [climate, TRADE],
                ("d1", "s2"): [TRADE],
                ("d2", "s1"): [TRADE, climate],
                ("d2", "s2"): [health],
            }
        ),
        {3: "Red Cross", 5: "Old Thing", 7: "Jane Doe"},
        _mentions({("d1", "s1"): [7, 3, 7], ("d1", "s2"): [3], ("d2", "s1"): [7], ("d3", "s1"): [5]}),
    )
    matrix = _matrix(tmp_path)
    cells = sorted(matrix.pop("cells"), key=lambda cell: (cell["topic"], cell["kb_id"]))
    # Health and Old Thing share no sentence with anything, but are still on their axis.
    assert matrix == {
        "topics": ["Trade", "Climate", "Health"],
        "entities": [
            {"kb_id": 7, "name": "Jane Doe"},
            {"kb_id": 3, "name": "Red Cross"},
            {"kb_id": 5, "name": "Old Thing"},
        ],
    }
    assert cells == [
        {"topic": "Climate", "kb_id": 3, "sentence_count": 1},
        {"topic": "Climate", "kb_id": 7, "sentence_count": 2},
        {"topic": "Trade", "kb_id": 3, "sentence_count": 2},
        {"topic": "Trade", "kb_id": 7, "sentence_count": 2},
    ]


@pytest.mark.parametrize(
    ("sizes", "topics", "entities"),
    [
        ({}, 10, 10),
        ({"topics": 5}, 5, 10),
        ({"topics": 20}, 20, 10),
        ({"entities": 5}, 10, 5),
        ({"entities": 20}, 10, 20),
    ],
    ids=["defaults", "fewest-topics", "most-topics", "fewest-entities", "most-entities"],
)
def test_ac1_ac3_each_axis_has_its_own_size_and_cells_join_only_what_is_on_them(
    tmp_path: Path, sizes: dict[str, int], topics: int, entities: int
):
    names = [f"Topic {number:02}" for number in range(1, 22)]
    _publish(
        tmp_path,
        # Everything shares one sentence, also what doesn't fit. Written backwards, so that the order of the files is
        # not the expected one.
        _assignments({("d1", "s1"): list(enumerate(names, start=1))[::-1]}),
        range(21, 0, -1),
        _mentions({("d1", "s1"): range(21, 0, -1)}),
    )
    matrix = _matrix(tmp_path, **sizes)
    assert matrix["topics"] == names[:topics]
    assert _entity_ids(matrix) == list(range(1, entities + 1))
    assert _counts(matrix) == {(name, kb_id): 1 for name in names[:topics] for kb_id in range(1, entities + 1)}
    assert all(_matrix(tmp_path, **sizes) == matrix for _ in range(4))


@pytest.mark.parametrize("axis", ["topics", "entities"])
@pytest.mark.parametrize("size", [4, 21])
def test_ac4_a_size_outside_the_range_returns_422(tmp_path: Path, axis: str, size: int):
    assert _client(tmp_path).get(URL, params={axis: size}).status_code == 422


def test_ac4_request_without_a_token_returns_401(tmp_path: Path):
    assert _client(tmp_path, authenticated=False).get(URL).status_code == 401


@pytest.mark.parametrize(
    "missing", ["snapshot", "topics", "entities", "mentions", "kb"], ids=lambda missing: f"no-{missing}"
)
def test_ac4_without_a_snapshot_topics_or_kb_files_all_lists_are_empty(tmp_path: Path, missing: str):
    if missing != "snapshot":
        _publish(
            tmp_path,
            [] if missing == "topics" else [(("d1", "s1"), TRADE)],
            [] if missing in ("entities", "kb") else [1],
            [] if missing in ("mentions", "kb") else _mentions({("d1", "s1"): [1]}),
        )
    assert _matrix(tmp_path) == EMPTY


@pytest.mark.parametrize(
    ("topic", "kb_id"),
    [pytest.param((1, None), 1, id="no-named-topics"), pytest.param(TRADE, 2, id="no-mentioned-entity-in-the-kb")],
)
def test_ac4_when_one_axis_is_empty_all_lists_are_empty(tmp_path: Path, topic: Topic, kb_id: int):
    # All files exist, and the other axis has an item.
    _publish(tmp_path, [(("d1", "s1"), topic)], [kb_id], _mentions({("d1", "s1"): [1]}))
    assert _matrix(tmp_path) == EMPTY


# ====================================================================================================================
# AC3: what counts as a shared sentence
# ====================================================================================================================
@pytest.mark.parametrize(
    ("topics", "mentions", "shared"),
    [
        pytest.param({("d1", "s1"): [TRADE]}, {("d1", "s1"): [1, 1, 1]}, 1, id="several-mentions-in-one-sentence"),
        pytest.param(
            {("d1", "s1"): [TRADE], ("d2", "s1"): [TRADE]},
            {("d1", "s1"): [1], ("d2", "s1"): [1]},
            2,
            id="same-sentence-id-in-two-documents",
        ),
        pytest.param({("d1", "s1"): [TRADE]}, {("d2", "s1"): [1]}, 0, id="same-sentence-id-in-another-document"),
        pytest.param({("d1", "s1"): [TRADE]}, {("d1", "s2"): [1]}, 0, id="another-sentence-of-the-document"),
        pytest.param({("a", "bc"): [TRADE]}, {("ab", "c"): [1]}, 0, id="ids-that-join-to-the-same-text"),
        pytest.param({NO_SENTENCE: [TRADE], ("d2", "s1"): [TRADE]}, {NO_SENTENCE: [1]}, 0, id="no-sentence-id"),
        pytest.param(
            {("d1", "s1"): [TRADE, (2, "Trade")], ("d1", "s2"): [(2, "Trade")]},
            {("d1", "s1"): [1], ("d1", "s2"): [1]},
            2,
            id="two-topics-with-the-same-name",
        ),
    ],
)
def test_ac3_a_sentence_counts_once_for_a_topic_and_an_entity(
    tmp_path: Path, topics: dict[Sentence, list[Topic]], mentions: dict[Sentence, list[int]], shared: int
):
    _publish(tmp_path, _assignments(topics), [1], _mentions(mentions))
    matrix = _matrix(tmp_path)
    assert (matrix["topics"], _entity_ids(matrix)) == (["Trade"], [1])
    assert _counts(matrix) == ({("Trade", 1): shared} if shared else {})


# ====================================================================================================================
# AC2: which topics and entities are returned, and their order
# ====================================================================================================================
def test_ac2_topics_are_those_with_the_most_sentences_with_ties_by_name(tmp_path: Path):
    shared: Sentence = ("d1", "s1")
    _publish(
        tmp_path,
        [
            *_in_new_sentences((1, "Repeated"), 1) * 9,
            *_in_new_sentences((2, None), 9),
            *_in_new_sentences((3, "Delta"), 2),
            *_in_new_sentences((4, "Alpha"), 2),
            *_in_new_sentences((5, "Charlie"), 3),
            # Two topics called "Bravo" have 4 sentences together, of which they share one.
            *_in_new_sentences((6, "Bravo"), 2),
            *_in_new_sentences((7, "Bravo"), 1),
            (shared, (6, "Bravo")),
            (shared, (7, "Bravo")),
            # One sentence in both counts once, so these 3 rows are only 2 sentences.
            (("d2", "s1"), (8, "Echo")),
            (("d2", "s1"), (9, "Echo")),
            (("d2", "s2"), (9, "Echo")),
            *_in_new_sentences((10, "Zulu"), 1),
        ],
        [1],
        _mentions({shared: [1]}),
    )
    assert _matrix(tmp_path, topics=6)["topics"] == ["Bravo", "Charlie", "Alpha", "Delta", "Echo", "Repeated"]


def test_ac2_entities_are_those_with_the_most_mentions_with_ties_by_lowest_id(tmp_path: Path):
    numbers = {100: 3, 9: 2, 10: 2, 200: 2, 4: 1, 30: 1}
    mentions = _mentions({NO_SENTENCE: [kb_id for kb_id, number in numbers.items() for _ in range(number)]})
    repeated: list[Mention] = [("repeated", NO_SENTENCE, 30)]
    # Entity 1 is no longer in the KB and entity 2 has no mentions, so neither may take up a place.
    gone = _mentions({NO_SENTENCE: [1] * 9})
    _publish(
        tmp_path,
        [(("d1", "s1"), TRADE)],
        [2, *numbers],
        [*mentions, *gone, *repeated],
        # The same annotation in another file is the same mention.
        repeated,
        repeated,
    )
    # Entity 30 has 2 mentions: its own and the repeated one.
    assert _entity_ids(_matrix(tmp_path, entities=5)) == [100, 9, 10, 30, 200]
    assert _entity_ids(_matrix(tmp_path)) == [100, 9, 10, 30, 200, 4]


# ====================================================================================================================
# One generation per response
# ====================================================================================================================
def test_ac3_everything_comes_from_one_generation_when_current_switches_during_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    expected: list[Matrix] = []
    for number, generation in ((2, "gen-0001"), (3, "gen-0002")):
        sentences: list[Sentence] = [("d1", f"s{index}") for index in range(number)]
        topic, name = f"Topic of {generation}", f"Entity of {generation}"
        _publish(
            tmp_path,
            _assignments({sentence: [(1, topic)] for sentence in sentences}),
            {1: name},
            _mentions({sentence: [1] for sentence in sentences}),
            generation=generation,
        )
        cells = [{"topic": topic, "kb_id": 1, "sentence_count": number}]
        expected.append({"topics": [topic], "entities": [{"kb_id": 1, "name": name}], "cells": cells})
    generations.write_current(tmp_path, "gen-0001")

    # The other generation is published right after every read of CURRENT, so each further read sees a switch.
    read_text = Path.read_text
    reads: list[str] = []

    def _read_then_switch(self: Path, *args: Any, **kwargs: Any) -> str:
        content = read_text(self, *args, **kwargs)
        if self == tmp_path / generations.CURRENT_FILE:
            reads.append(content.strip())
            generations.write_current(tmp_path, "gen-0002" if reads[-1] == "gen-0001" else "gen-0001")
        return content

    monkeypatch.setattr(Path, "read_text", _read_then_switch)
    matrix = _matrix(tmp_path)

    assert reads
    assert matrix in expected
