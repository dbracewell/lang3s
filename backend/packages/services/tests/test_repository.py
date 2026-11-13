from unittest.mock import AsyncMock, MagicMock

import pytest
from lang3s.services.common.text_models import TextAnnotationModel
from lang3s.services.domain.ontology.models import OntologyModel
from lang3s.services.domain.ontology.repository import OntologyRepository, _build_schema  # pyright: ignore[reportPrivateUsage]
from lang3s.services.domain.search.repository import SearchRepository
from sqlalchemy_utils import Ltree


def test_build_schema_single_root_and_hierarchy():
    root = OntologyModel(
        id=1,
        name="ALL",
        parent_id=None,
        description="Root",
        color="#ffffff",
        path=Ltree("ALL"),
        properties={},
    )
    root.mappings = []
    child = OntologyModel(
        id=2,
        name="Entity",
        parent_id=1,
        description="Entity concept",
        color="#0000ff",
        path=Ltree("ALL.Entity"),
        properties={},
    )
    child.mappings = []

    ontology = _build_schema([root, child])
    assert ontology.root.name == "ALL"
    assert len(ontology.root.children) == 1
    assert ontology.root.children[0].name == "Entity"
    assert ontology.root.children[0].parent_node is ontology.root


def test_build_schema_rejects_multiple_roots():
    root1 = OntologyModel(
        id=1,
        name="ROOT1",
        parent_id=None,
        description="Root 1",
        color="#fff",
        path=Ltree("ROOT1"),
        properties={},
    )
    root1.mappings = []
    root2 = OntologyModel(
        id=2,
        name="ROOT2",
        parent_id=None,
        description="Root 2",
        color="#fff",
        path=Ltree("ROOT2"),
        properties={},
    )
    root2.mappings = []

    with pytest.raises(ValueError, match="Invalid state more than one root"):
        _build_schema([root1, root2])


@pytest.mark.anyio
async def test_ontology_repository_caching_and_refresh():
    root = OntologyModel(
        id=1,
        name="ALL",
        parent_id=None,
        description="Root",
        color="#fff",
        path=Ltree("ALL"),
        properties={},
    )
    root.mappings = []

    session = AsyncMock()
    mock_scalars = MagicMock()
    mock_scalars.all.return_value = [root]
    session.scalars.return_value = mock_scalars

    repo = OntologyRepository(session)
    ont1 = await repo.get_ontology(refresh=True)
    assert ont1.root.name == "ALL"
    assert session.scalars.call_count == 1

    # Second call without refresh should return cached singleton without query
    ont2 = await repo.get_ontology(refresh=False)
    assert ont2 is ont1
    assert session.scalars.call_count == 1

    # Call with refresh=True should query session again
    ont3 = await repo.get_ontology(refresh=True)
    assert ont3 is not None
    assert session.scalars.call_count == 2


@pytest.mark.anyio
async def test_search_repository_embedding_search():
    session = AsyncMock()
    mock_execute = MagicMock()

    anno = TextAnnotationModel(
        id="anno-1",
        content="Artificial intelligence",
        cleaned="artificial intelligence",
        normalized="artificial intelligence",
        start=0,
        end=2,
        type_="entity",
        value="CONCEPT",
        source="core",
        mapping="none",
        sentence_index=0,
        sentence_id="sent-1",
        is_stopword=False,
    )
    # Mock result with (annotation, distance)
    mock_execute.all.return_value = [(anno, 0.15)]
    session.execute.return_value = mock_execute

    repo = SearchRepository(session)
    results = await repo.embedding_search(
        annotation_type="entity",
        embedding=[0.1] * 128,
        min_similarity=0.7,
        limit=5,
    )
    assert len(results) == 1
    assert results[0].id == "anno-1"
    assert results[0].content == "Artificial intelligence"
    assert pytest.approx(results[0].score, 0.01) == 0.85


@pytest.mark.anyio
async def test_search_repository_embedding_document_search_without_annotation_type():
    session = AsyncMock()
    session.scalars.return_value = ["doc-1"]

    repo = SearchRepository(session)
    doc_ids = await repo.embedding_document_search(
        embedding=[0.1] * 128,
        annotation_type=None,
    )
    assert doc_ids == ["doc-1"]
    session.scalars.assert_awaited_once()


@pytest.mark.anyio
async def test_search_repository_fuzzy_escapes_wildcards():
    session = AsyncMock()
    mock_stream = MagicMock()

    async def empty_partitions(_size):
        if False:
            yield []

    mock_stream.partitions = empty_partitions
    session.stream_scalars.return_value = mock_stream

    repo = SearchRepository(session)
    results = await repo.search(query="100%_off\\", annotation_type="entity", mode="fuzzy")
    assert results == []
    stmt = session.stream_scalars.call_args.args[0]
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "100\\%\\_off\\\\" in compiled
