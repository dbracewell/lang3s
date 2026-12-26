"""Tests for ``GET /analytics/kb_network`` (story 174).

KB Parquet files live in ``tmp_path``; the ontology repository is a fake that serves a real ``Ontology``. No models,
GPU, network or database are used.
"""

from collections.abc import Iterable, Mapping, Sequence
from itertools import combinations, count
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from lang3s.nlp.ontology import Ontology, OntologyEntry
from lang3s.services.apps.main import app as main_app
from lang3s.services.apps.main import global_coded_exception_handler
from lang3s.services.common.exceptions import CodedException
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.analytics import generations, snapshots
from lang3s.services.domain.analytics.repository import AnalyticsRepository, get_analytics_repository
from lang3s.services.domain.analytics.router import analytics_router
from lang3s.services.domain.ontology.router import get_ontology_repository

USER = AuthedUser(user_id="user-1", role="user", permissions={})
URL = "/analytics/kb_network"
PERSON = "ALL.Entity.Person"

type Sentence = tuple[str | None, str | None]
"""``(document_id, sentence_id)``."""
type Mention = tuple[str | None, Sentence, int]
"""``(annotation_id, sentence, kb_entity_id)``."""

NO_SENTENCE: Sentence = ("d1", None)
_annotation_numbers = count()


def _node(path: str, *children: OntologyEntry, name: str | None = None, color: str = "GRAY") -> OntologyEntry:
    return OntologyEntry(
        name=name or path.rsplit(".", 1)[-1], path=path, description=path, color=color, children=list(children)
    )


ONTOLOGY = Ontology(
    root=_node(
        "ALL",
        _node(
            "ALL.Entity",
            _node(PERSON, color="GREEN"),
            _node("ALL.Entity.Social_Group", name="Social group", color="AMBER"),
        ),
    )
)


class FakeOntologyRepository:
    """Stands in for ``OntologyRepository``."""

    async def get_ontology(self) -> Ontology:
        return ONTOLOGY


def _mentions(sentences: Mapping[Sentence, Iterable[int]]) -> list[Mention]:
    """Return one mention, with an annotation id of its own, per KB id listed for each sentence."""
    return [
        (f"a{next(_annotation_numbers)}", sentence, kb_id) for sentence, kb_ids in sentences.items() for kb_id in kb_ids
    ]


def _shared(weights: Mapping[tuple[int, int], int]) -> list[Mention]:
    """Return mentions that make each pair share its number of sentences, in sentences without other entities."""
    return _mentions({(f"d{a}-{b}", f"s{i}"): (a, b) for (a, b), weight in weights.items() for i in range(weight)})


def _publish(
    root: Path,
    entities: Mapping[int, tuple[str, str]] | Iterable[int],
    *jobs: Sequence[Mention],
    generation: str = "gen-0001",
) -> None:
    """Publish a generation with one mention file per job and these KB entities, as ``id: (name, path)`` or ids."""
    named = entities if isinstance(entities, Mapping) else {kb_id: (f"Entity {kb_id}", PERSON) for kb_id in entities}
    (root / generation / "annotations").mkdir(parents=True)
    generations.write_current(root, generation)
    snapshots.replace_kb_entities_dir(
        root,
        [
            [
                {"kb_entity_id": kb_id, "canonical_name": name, "ontology_path": path}
                for kb_id, (name, path) in named.items()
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
    app.dependency_overrides[get_ontology_repository] = FakeOntologyRepository
    return TestClient(app, raise_server_exceptions=False)


def _network(root: Path, limit: int | None = None) -> dict[str, list[dict[str, Any]]]:
    response = _client(root).get(URL, params={} if limit is None else {"limit": limit})
    assert response.status_code == 200, response.text
    return response.json()


def _node_counts(network: dict[str, list[dict[str, Any]]]) -> list[tuple[int, int]]:
    return [(node["kb_id"], node["mention_count"]) for node in network["nodes"]]


def _edge_weights(network: dict[str, list[dict[str, Any]]]) -> list[tuple[int, int, int]]:
    return [(edge["source"], edge["target"], edge["shared_sentence_count"]) for edge in network["edges"]]


# ====================================================================================================================
# AC1 and AC4: contract, limits, authentication and missing files
# ====================================================================================================================
def test_ac1_openapi_registers_analytics_kb_network():
    paths = main_app.openapi()["paths"]
    assert URL in paths
    assert paths[URL]["get"]["operationId"] == "analyticsKbNetwork"


def test_ac1_ac2_returns_nodes_with_their_current_type_and_the_edges_between_them(tmp_path: Path):
    _publish(
        tmp_path,
        {
            7: ("Jane Doe", PERSON),
            3: ("Red Cross", "ALL.Entity.Social_Group"),
            # This type is no longer in the ontology.
            5: ("Old Thing", "ALL.Entity.Old_Type"),
        },
        _mentions({("d1", "s1"): [7, 3], ("d1", "s2"): [3, 7, 7], ("d2", "s1"): [5, 7]}),
    )
    assert _network(tmp_path) == {
        "nodes": [
            {"kb_id": 7, "name": "Jane Doe", "ontology_name": "Person", "color": "GREEN", "mention_count": 4},
            {"kb_id": 3, "name": "Red Cross", "ontology_name": "Social group", "color": "AMBER", "mention_count": 2},
            {"kb_id": 5, "name": "Old Thing", "ontology_name": "Old_Type", "color": None, "mention_count": 1},
        ],
        "edges": [{"source": 3, "target": 7, "shared_sentence_count": 2}],
    }


@pytest.mark.parametrize(("limit", "expected"), [(5, 5), (None, 30), (50, 50)], ids=["lowest", "default", "highest"])
def test_ac1_limit_is_the_number_of_nodes(tmp_path: Path, limit: int | None, expected: int):
    _publish(tmp_path, range(1, 52), _mentions({("d1", "s1"): range(1, 52)}))
    assert _node_counts(_network(tmp_path, limit)) == [(kb_id, 1) for kb_id in range(1, expected + 1)]


@pytest.mark.parametrize("limit", [4, 51])
def test_ac4_a_limit_outside_the_range_returns_422(tmp_path: Path, limit: int):
    assert _client(tmp_path).get(URL, params={"limit": limit}).status_code == 422


def test_ac4_request_without_a_token_returns_401(tmp_path: Path):
    assert _client(tmp_path, authenticated=False).get(URL).status_code == 401


@pytest.mark.parametrize(
    ("published", "entities", "mentions"),
    [
        pytest.param(False, [], [], id="no-snapshot"),
        pytest.param(True, [], [], id="no-kb-files"),
        pytest.param(True, [1, 2], [], id="only-entities"),
        pytest.param(True, [], _shared({(1, 2): 2}), id="only-mentions"),
    ],
)
def test_ac4_without_a_snapshot_or_kb_files_both_lists_are_empty(
    tmp_path: Path, published: bool, entities: list[int], mentions: list[Mention]
):
    if published:
        _publish(tmp_path, entities, mentions)
    assert _network(tmp_path) == {"nodes": [], "edges": []}


# ====================================================================================================================
# AC2 and AC3: what counts as a mention and as a shared sentence
# ====================================================================================================================
@pytest.mark.parametrize(
    ("sentences", "shared"),
    [
        pytest.param({("d1", "s1"): [1, 2]}, 0, id="one-sentence-is-too-few"),
        pytest.param({("d1", "s1"): [1, 2], ("d1", "s2"): [2, 1]}, 2, id="either-order-is-one-pair"),
        pytest.param({("d1", "s1"): [1, 2, 1, 2]}, 0, id="repeated-in-one-sentence"),
        pytest.param({("d1", "s1"): [1, 1, 1, 2, 2], ("d1", "s2"): [1, 2]}, 2, id="repeated-in-one-of-two-sentences"),
        pytest.param({("d1", "s1"): [1, 2], ("d2", "s1"): [1, 2]}, 2, id="same-sentence-id-in-two-documents"),
        pytest.param(
            {("d1", "s1"): [1], ("d2", "s1"): [2], ("d1", "s2"): [1], ("d2", "s2"): [2]},
            0,
            id="never-in-the-same-document",
        ),
        pytest.param({("a", "bc"): [1, 2], ("ab", "c"): [1, 2]}, 2, id="ids-that-join-to-the-same-text"),
        pytest.param({("d1", None): [1, 2], ("d2", None): [1, 2], ("d3", "s1"): [1, 2]}, 0, id="no-sentence-id"),
        pytest.param({("d1", "s1"): [1, 1], ("d1", "s2"): [1, 1]}, 0, id="entity-with-itself"),
    ],
)
def test_ac2_ac3_a_sentence_counts_once_for_each_pair_in_it(
    tmp_path: Path, sentences: dict[Sentence, list[int]], shared: int
):
    _publish(tmp_path, [1, 2], _mentions(sentences))
    network = _network(tmp_path)
    assert _edge_weights(network) == ([(1, 2, shared)] if shared else [])
    # Every mention counts, whether or not it shares a sentence.
    mentioned = [kb_id for kb_ids in sentences.values() for kb_id in kb_ids]
    assert dict(_node_counts(network)) == {kb_id: mentioned.count(kb_id) for kb_id in set(mentioned)}


def test_ac2_an_annotation_in_two_files_is_one_mention(tmp_path: Path):
    _publish(tmp_path, [1], [("a1", ("d1", "s1"), 1), ("a2", ("d1", "s2"), 1)], [("a1", ("d1", "s1"), 1)])
    assert _node_counts(_network(tmp_path)) == [(1, 2)]


# ====================================================================================================================
# AC2 and AC3: which nodes and edges are returned, and their order
# ====================================================================================================================
def test_ac2_ac3_nodes_are_the_most_mentioned_entities_with_ties_by_lowest_id(tmp_path: Path):
    counts = {100: 3, 9: 2, 10: 2, 200: 2, 4: 1, 30: 1, 2: 1}
    mentions = [mention for kb_id, n in counts.items() for mention in _mentions({NO_SENTENCE: [kb_id] * n})]
    # Entity 1 has the most mentions but is no longer in the KB, so it must not take up a place.
    _publish(tmp_path, list(counts), [*mentions, *_mentions({NO_SENTENCE: [1] * 9})])
    assert _node_counts(_network(tmp_path, limit=6)) == [(100, 3), (9, 2), (10, 2), (200, 2), (2, 1), (4, 1)]


def test_ac2_ac3_edges_are_the_100_with_the_most_shared_sentences_between_returned_nodes(tmp_path: Path):
    # Fifteen entities make 105 pairs, five more than fit.
    returned = [*range(2, 16), 100]
    weights = dict.fromkeys(combinations(returned, 2), 2)
    # The pairs that would come last by id, and one in the middle, share the most sentences.
    weights |= {(15, 100): 4, (14, 100): 3, (9, 10): 3}
    # Entity 1 shares more sentences with each of the others, but has too few mentions to be returned.
    outside = {(1, kb_id): 5 for kb_id in returned}
    extra_mentions = _mentions({NO_SENTENCE: [kb_id for kb_id in returned for _ in range(100)]})
    # Written backwards, so that the order of the files is not the expected one.
    mentions = [*_shared(weights), *_shared(outside), *extra_mentions][::-1]
    _publish(tmp_path, [1, *returned], mentions)

    network = _network(tmp_path, limit=len(returned))

    assert {kb_id for kb_id, _ in _node_counts(network)} == set(returned)
    ordered = sorted(((*pair, weight) for pair, weight in weights.items()), key=lambda edge: (-edge[2], *edge[:2]))
    assert _edge_weights(network) == ordered[:100]


# ====================================================================================================================
# AC3: one generation per response
# ====================================================================================================================
def test_ac3_nodes_and_edges_come_from_one_generation_when_current_switches_during_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for generation, weight in (("gen-0001", 2), ("gen-0002", 3)):
        _publish(
            tmp_path,
            {kb_id: (f"{generation} {kb_id}", PERSON) for kb_id in (1, 2)},
            _shared({(1, 2): weight}),
            generation=generation,
        )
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
    network = _network(tmp_path)

    assert reads
    generation, weight = network["nodes"][0]["name"].split()[0], network["nodes"][0]["mention_count"]
    assert (generation, weight) in {("gen-0001", 2), ("gen-0002", 3)}
    assert [node["name"] for node in network["nodes"]] == [f"{generation} 1", f"{generation} 2"]
    assert _edge_weights(network) == [(1, 2, weight)]
