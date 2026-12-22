"""Tests for story 162: KB browse, entity profile, and entity events API."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from lang3s.nlp.schema import Document, Text
from lang3s.services.apps.main import app as main_app
from lang3s.services.common.exceptions import CodedException, ErrorDetail, NotFoundException
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.security import AuthedUser, require_auth
from lang3s.services.domain.kb.repository import KBRepository
from lang3s.services.domain.text.router import document_router, get_text_repository


def _compile_sql(stmt: Any) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _fake_entity_model(
    *,
    entity_id: int = 1,
    canonical_name: str = "Barack Obama",
    ontology_path: str = "ALL.Entity.Physical.Animate.Person",
    aliases: list[str] | None = None,
    type_counts: dict[str, int] | None = None,
    mention_count: int = 12,
    document_count: int = 4,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=entity_id,
        canonical_name=canonical_name,
        ontology_path=ontology_path,
        aliases=aliases if aliases is not None else ["Barack Obama", "Obama"],
        type_counts=type_counts if type_counts is not None else {ontology_path: 4},
        mention_count=mention_count,
        document_count=document_count,
    )


def _build_kb_api_app(*, user: AuthedUser | None, kb_repo: Any = None) -> FastAPI:
    from lang3s.services.domain.kb.router import get_kb_repository, kb_router

    app = FastAPI()

    @app.exception_handler(CodedException)
    async def _coded_handler(_req: Any, exc: CodedException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.code,
            content=ErrorDetail(code=exc.code, detail=str(exc), reason=exc.reason).model_dump(exclude_none=True),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_req: Any, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=ErrorDetail(code=422, detail=str(exc), reason="validation_error").model_dump(),
        )

    app.include_router(kb_router)
    if user is not None:
        app.dependency_overrides[require_auth] = lambda: user
    if kb_repo is not None:
        app.dependency_overrides[get_kb_repository] = lambda: kb_repo
    return app


# ====================================================================================================================
# OpenAPI registration (AC1, AC2, AC3, AC5)
# ====================================================================================================================


def test_main_app_mounts_kb_read_endpoints_with_expected_operation_ids():
    paths = main_app.openapi()["paths"]
    assert paths["/kb/entities"]["get"]["operationId"] == "kbListEntities"
    assert paths["/kb/entities/{kb_id}"]["get"]["operationId"] == "kbGetEntity"
    assert paths["/kb/entities/{kb_id}/events"]["get"]["operationId"] == "kbGetEntityEvents"


def test_ac5_text_annotation_openapi_schema_and_document_route_include_kb_id():
    schema = main_app.openapi()
    ta_schema = schema["components"]["schemas"]["TextAnnotation"]
    assert "kb_id" in ta_schema["properties"]

    doc = Document(
        id="doc-1",
        title="Sample",
        text=Text(id="txt-1", document_id="doc-1", content="Barack Obama spoke.", start=0, end=19),
    )
    doc.text.add_annotation(
        id="s1",
        start=0,
        end=19,
        content="Barack Obama spoke.",
        value="sentence",
        type_="sentence",
        source="spacy",
        sentence_index=0,
    )
    ann = doc.text.add_annotation(
        id="e1",
        start=0,
        end=12,
        content="Barack Obama",
        value="Person",
        type_="entity",
        source="ner",
        sentence_index=0,
    )
    ann.kb_id = 42

    text_repo = MagicMock()
    text_repo.get_document = AsyncMock(return_value=doc)

    app = FastAPI()
    app.include_router(document_router)
    app.dependency_overrides[require_auth] = lambda: AuthedUser(user_id="u1", role="analyst", permissions={})
    app.dependency_overrides[get_text_repository] = lambda: text_repo

    with TestClient(app) as client:
        resp = client.get("/doc/doc-1")

    assert resp.status_code == 200
    annotations = resp.json()["text"]["annotations"]
    entity_ann = next(a for a in annotations if a["id"] == "e1")
    assert entity_ann["kb_id"] == 42


# ====================================================================================================================
# AC1: KBRepository.list_entities (search, ontology subtree nodes, order_by, pagination)
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac1_list_entities_filters_by_search_nodes_orders_and_paginates():
    from lang3s.services.domain.kb.schemas import KBEntityListQuery

    executed_sql: list[str] = []
    entity_row = (_fake_entity_model(entity_id=7), "Person", "#2563eb")

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=lambda stmt: (executed_sql.append(_compile_sql(stmt)), 30)[1])

    async def _execute(stmt: Any) -> MagicMock:
        executed_sql.append(_compile_sql(stmt))
        result = MagicMock()
        result.all = MagicMock(return_value=[entity_row])
        return result

    session.execute = AsyncMock(side_effect=_execute)

    repo = KBRepository(session)
    query = KBEntityListQuery(
        search="obama",
        nodes=["ALL.Entity.Physical.Animate"],
        order_by="document_count",
        cursor=2,
        limit=10,
    )
    resp = await repo.list_entities(query)

    assert resp.total == 30
    assert resp.total_pages == 3
    assert resp.next_cursor == 3
    assert resp.previous_cursor == 1
    assert len(resp.items) == 1
    item = resp.items[0]
    assert item.id == 7
    assert item.canonical_name == "Barack Obama"
    assert item.ontology_name == "Person"
    assert item.color == "#2563eb"
    assert item.aliases == ["Barack Obama", "Obama"]
    assert item.mention_count == 12
    assert item.document_count == 4

    list_sql = executed_sql[-1]
    # Case-insensitive search on canonical_name and aliases
    assert "ILIKE" in list_sql.upper()
    assert "canonical_name" in list_sql
    assert "aliases" in list_sql
    # Ontology subtree filtering (exact node + descendants)
    assert "ALL.Entity.Physical.Animate" in list_sql
    assert "ALL.Entity.Physical.Animate.%" in list_sql
    # Ordering & pagination
    assert "ORDER BY kb_entities.document_count DESC" in list_sql
    assert "LIMIT 10" in list_sql
    assert "OFFSET 10" in list_sql


@pytest.mark.parametrize(
    ("order_by", "expected_fragment"),
    [
        ("mention_count", "ORDER BY kb_entities.mention_count DESC"),
        ("document_count", "ORDER BY kb_entities.document_count DESC"),
        ("canonical_name", "ORDER BY lower(kb_entities.canonical_name) ASC"),
    ],
)
@pytest.mark.anyio
async def test_ac1_list_entities_order_by_variants(order_by: str, expected_fragment: str):
    from lang3s.services.domain.kb.schemas import KBEntityListQuery

    executed_sql: list[str] = []
    session = MagicMock()
    session.scalar = AsyncMock(return_value=0)

    async def _execute(stmt: Any) -> MagicMock:
        executed_sql.append(_compile_sql(stmt))
        result = MagicMock()
        result.all = MagicMock(return_value=[])
        return result

    session.execute = AsyncMock(side_effect=_execute)

    repo = KBRepository(session)
    query = KBEntityListQuery(order_by=order_by)  # type: ignore[arg-type]
    resp = await repo.list_entities(query)

    assert resp.items == []
    assert expected_fragment in executed_sql[-1]


# ====================================================================================================================
# AC2: KBRepository.get_entity_profile
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac2_get_entity_profile_returns_core_cooccurring_docs_and_sentences():
    executed_sql: list[str] = []
    entity_model = _fake_entity_model(entity_id=10, canonical_name="Barack Obama", mention_count=8, document_count=3)

    responses: list[Any] = [
        [(entity_model, "Person", "#2563eb")],  # 1. core entity + ontology
        [
            (
                20,
                "United Nations",
                "ALL.Entity.Abstract.Social_And_Collective.Organization",
                "Organization",
                "#16a34a",
                5,
            )
        ],
        [("doc-1", "UN Address", 4), ("doc-2", "Summit", 2)],
        [("sent-1", "doc-1", "UN Address", "Barack Obama addressed the United Nations.")],
    ]
    call_idx = 0

    async def _execute(stmt: Any) -> MagicMock:
        nonlocal call_idx
        executed_sql.append(_compile_sql(stmt))
        rows = responses[call_idx]
        call_idx += 1
        result = MagicMock()
        result.first = MagicMock(return_value=rows[0] if rows else None)
        result.all = MagicMock(return_value=rows)
        return result

    session = MagicMock()
    session.execute = AsyncMock(side_effect=_execute)

    repo = KBRepository(session)
    profile = await repo.get_entity_profile(10)

    assert profile.id == 10
    assert profile.canonical_name == "Barack Obama"
    assert profile.ontology_name == "Person"
    assert profile.color == "#2563eb"
    assert profile.type_counts == {"ALL.Entity.Physical.Animate.Person": 4}
    assert len(profile.co_occurring_entities) == 1
    assert profile.co_occurring_entities[0].id == 20
    assert profile.co_occurring_entities[0].shared_sentence_count == 5
    assert len(profile.linked_documents) == 2
    assert profile.linked_documents[0].document_id == "doc-1"
    assert profile.linked_documents[0].mention_count == 4
    assert len(profile.sample_sentences) == 1
    assert profile.sample_sentences[0].sentence_id == "sent-1"
    assert "United Nations" in profile.sample_sentences[0].content

    # Co-occurrence query excludes self and joins on sentence_id
    assert "!= 10" in executed_sql[1]
    assert "sentence_id" in executed_sql[1]


@pytest.mark.anyio
async def test_ac2_get_entity_profile_raises_not_found_for_unknown_kb_id():
    session = MagicMock()
    result = MagicMock()
    result.first = MagicMock(return_value=None)
    session.execute = AsyncMock(return_value=result)

    repo = KBRepository(session)
    with pytest.raises(NotFoundException):
        await repo.get_entity_profile(99999)


# ====================================================================================================================
# AC3: KBRepository.get_entity_events (role rollup including coreferring pronouns via kb_entity_mentions)
# ====================================================================================================================


@pytest.mark.anyio
async def test_ac3_get_entity_events_rolls_up_all_five_roles_including_pronoun_mentions():
    executed_sql: list[str] = []
    event_rows = [
        ("ev-1", "signed", "Event.Agreement", "agent", "m-pronoun", "He", "s-1", "He signed the treaty.", "doc-1"),
        (
            "ev-2",
            "met",
            "Event.Meeting",
            "patient",
            "m-name",
            "Barack Obama",
            "s-2",
            "Leaders met Barack Obama.",
            "doc-2",
        ),
    ]

    scalar_calls = 0

    async def _scalar(stmt: Any) -> Any:
        nonlocal scalar_calls
        executed_sql.append(_compile_sql(stmt))
        scalar_calls += 1
        if scalar_calls == 1:
            return 10  # entity exists check
        return 2  # total count

    async def _execute(stmt: Any) -> MagicMock:
        executed_sql.append(_compile_sql(stmt))
        result = MagicMock()
        result.all = MagicMock(return_value=event_rows)
        return result

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=_scalar)
    session.execute = AsyncMock(side_effect=_execute)

    repo = KBRepository(session)
    resp = await repo.get_entity_events(10, PaginatedQuery(cursor=1, limit=25))

    assert resp.total == 2
    assert resp.total_pages == 1
    assert len(resp.items) == 2
    # Pronoun mention linked through kb_entity_mentions is rolled up as an agent role
    assert resp.items[0].event_id == "ev-1"
    assert resp.items[0].predicate == "signed"
    assert resp.items[0].role == "agent"
    assert resp.items[0].mention_text == "He"
    assert resp.items[0].sentence_content == "He signed the treaty."
    assert resp.items[0].document_id == "doc-1"
    assert resp.items[1].role == "patient"

    events_sql = executed_sql[-1]
    # All 5 event argument columns joined against kb_entity_mentions.annotation_id and narrowed by document_id
    for col in ("agent_id", "patient_id", "complement_id", "location_id", "time_id"):
        assert col in events_sql
    assert "kb_entity_mentions" in events_sql
    assert "ev_agent.document_id = kb_entity_mentions.document_id" in events_sql


@pytest.mark.anyio
async def test_ac3_get_entity_events_raises_not_found_for_unknown_kb_id():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)

    repo = KBRepository(session)
    with pytest.raises(NotFoundException):
        await repo.get_entity_events(99999, PaginatedQuery())


# ====================================================================================================================
# AC1-AC4: Router endpoint behavior (200, 404, 422, 401)
# ====================================================================================================================


def test_router_list_entities_passes_query_and_returns_200():
    from lang3s.services.domain.kb.schemas import KBEntityListResponse, KBEntitySummary

    expected = KBEntityListResponse(
        items=[
            KBEntitySummary(
                id=1,
                canonical_name="Barack Obama",
                ontology_path="ALL.Entity.Physical.Animate.Person",
                ontology_name="Person",
                color="#2563eb",
                aliases=["Obama"],
                mention_count=5,
                document_count=2,
            )
        ],
        total=1,
        total_pages=1,
    )
    repo = MagicMock()
    repo.list_entities = AsyncMock(return_value=expected)
    user = AuthedUser(user_id="u1", role="analyst", permissions={})
    app = _build_kb_api_app(user=user, kb_repo=repo)

    with TestClient(app) as client:
        resp = client.get(
            "/kb/entities?search=obama&nodes=ALL.Entity.Physical&order_by=mention_count&cursor=1&limit=10"
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["canonical_name"] == "Barack Obama"
    from lang3s.services.domain.kb.schemas import KBEntityListQuery

    repo.list_entities.assert_awaited_once_with(
        KBEntityListQuery(
            search="obama",
            nodes=["ALL.Entity.Physical"],
            order_by="mention_count",
            cursor=1,
            limit=10,
        )
    )


@pytest.mark.parametrize(
    "query_string",
    [
        "nodes=INVALID..PATH",
        "nodes=bad%20path",
        "nodes=foo;DROP",
        "order_by=unknown_col",
    ],
)
def test_ac4_list_entities_returns_422_for_invalid_nodes_or_order_by(query_string: str):
    repo = MagicMock()
    repo.list_entities = AsyncMock()
    user = AuthedUser(user_id="u1", role="analyst", permissions={})
    app = _build_kb_api_app(user=user, kb_repo=repo)

    with TestClient(app) as client:
        resp = client.get(f"/kb/entities?{query_string}")

    assert resp.status_code == 422
    assert resp.json()["code"] == 422
    repo.list_entities.assert_not_awaited()


def test_ac4_get_entity_and_events_return_404_when_unknown():
    repo = MagicMock()
    repo.get_entity_profile = AsyncMock(side_effect=NotFoundException("KB entity not found"))
    repo.get_entity_events = AsyncMock(side_effect=NotFoundException("KB entity not found"))
    user = AuthedUser(user_id="u1", role="analyst", permissions={})
    app = _build_kb_api_app(user=user, kb_repo=repo)

    with TestClient(app) as client:
        r1 = client.get("/kb/entities/99999")
        r2 = client.get("/kb/entities/99999/events")

    assert r1.status_code == 404
    assert r2.status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/kb/entities",
        "/kb/entities/1",
        "/kb/entities/1/events",
    ],
)
def test_ac4_kb_read_endpoints_return_401_when_unauthenticated(path: str):
    repo = MagicMock()
    app = _build_kb_api_app(user=None, kb_repo=repo)

    with TestClient(app) as client:
        resp = client.get(path)

    assert resp.status_code == 401


@pytest.mark.anyio
async def test_m1_t1_list_entities_escapes_like_wildcards_and_clamps_previous_cursor():
    from lang3s.services.domain.kb.schemas import KBEntityListQuery

    executed_sql: list[str] = []
    session = MagicMock()
    session.scalar = AsyncMock(return_value=10)

    async def _execute(stmt: Any) -> MagicMock:
        executed_sql.append(_compile_sql(stmt))
        result = MagicMock()
        result.all = MagicMock(return_value=[])
        return result

    session.execute = AsyncMock(side_effect=_execute)

    repo = KBRepository(session)
    query = KBEntityListQuery(
        search=r"100%_foo\bar",
        nodes=["ALL.Entity.Abstract.Social_And_Collective"],
        cursor=5,
        limit=10,
    )
    resp = await repo.list_entities(query)

    assert resp.total == 10
    assert resp.total_pages == 1
    assert resp.next_cursor is None
    assert resp.previous_cursor == 1

    sql = executed_sql[-1]
    assert r"100\%%\_foo\\bar" in sql
    assert r"ALL.Entity.Abstract.Social\_And\_Collective.%%" in sql
    assert "ESCAPE" in sql.upper()
