from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from lang3s.core import get_logger
from lang3s.core.schema import Job, JobCreateRequest, JobType
from lang3s.services.common.deps import RedisDep
from lang3s.services.common.event import EventType, publish_event
from lang3s.services.common.exceptions import (
    ConflictException,
    ErrorDetail,
    ForbiddenException,
    NotFoundException,
    UnprocessableEntityException,
)
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.security import AuthenticatedUserDep
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.metadata.models import DataType, MetadataSource
from lang3s.services.domain.metadata.router import MetadataRepositoryDep
from lang3s.services.domain.ontology.router import OntologyRepositoryDep

from .rebuild import ANALYTICS_LOCK_KEY, LOCK_TIMEOUT, REBUILD_JOB_NAME, start_rebuild
from .repository import AnalyticsRepository, get_analytics_repository
from .schemas import (
    METADATA_CATEGORIES,
    AnalyticsOverview,
    AnalyticsQuery,
    AnalyticsResponse,
    EntityCoOccurrenceQuery,
    EntityCoOccurrenceResponse,
    EntityCountQuery,
    EntityCountResponse,
    KbNetwork,
    KbNetworkQuery,
    TopicEntityMatrix,
    TopicEntityMatrixQuery,
    TypeBreakdownKind,
    TypeBreakdownNode,
)

logger = get_logger(__name__)

type AnalyticsRepositoryDep = Annotated[AnalyticsRepository, Depends(get_analytics_repository)]
type JobRepositoryDep = Annotated[JobRepository, Depends(get_jobs_repository)]

analytics_router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"],
    responses={
        401: {"model": ErrorDetail, "description": "Unauthorized"},
        400: {"model": ErrorDetail, "description": "Bad Request"},
    },
)


_NUMERIC_OR_BOOLEAN_TYPES = frozenset({DataType.int, DataType.float, DataType.boolean})
"""Metadata data types eligible for ``value=metadata_value`` aggregation."""


_ENTITY_PATH = "ALL.Entity"
"""Ontology path of the node that all entity nodes descend from."""


def _is_within(path: str, root: str) -> bool:
    """Whether the ontology node ``path`` is ``root`` or one of its descendants."""
    return path == root or path.startswith(f"{root}.")


@analytics_router.get(
    "/overview",
    operation_id="analyticsOverview",
    response_model=AnalyticsOverview,
)
async def overview(
    repository: AnalyticsRepositoryDep,
    ontology_repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> AnalyticsOverview:
    """Return the size of the corpus and how much of it is annotated. Without a snapshot, every count is ``0``."""
    ontology = await ontology_repository.get_ontology()
    entity_mappings = {mapping: path for mapping, path in ontology.mappings.items() if _is_within(path, _ENTITY_PATH)}
    kb_eligible_mappings = [mapping for mapping, path in entity_mappings.items() if ontology.is_kb_eligible(path)]
    return await repository.overview(list(entity_mappings), kb_eligible_mappings)


@analytics_router.get(
    "/type_breakdown",
    operation_id="analyticsTypeBreakdown",
    response_model=list[TypeBreakdownNode],
)
async def type_breakdown(
    kind: TypeBreakdownKind,
    repository: AnalyticsRepositoryDep,
    ontology_repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> list[TypeBreakdownNode]:
    """Return the ontology nodes that annotations are mapped to, with their ancestors. Parents come first.

    ``entity`` covers the entity nodes. ``event`` covers annotations of type ``event``, under any node.
    """
    ontology = await ontology_repository.get_ontology()
    root = _ENTITY_PATH if kind == "entity" else ontology.root.path
    mappings = {mapping: path for mapping, path in ontology.mappings.items() if _is_within(path, root)}
    counts = await repository.type_counts(kind, mappings)
    return [
        TypeBreakdownNode(
            path=node.path,
            parent_path=node.path.rpartition(".")[0] if node.path != root else None,
            name=node.name,
            color=node.color,
            mention_count=counts.get(node.path, 0),
        )
        for node in ontology.nodes
        if _is_within(node.path, root) and any(_is_within(path, node.path) for path in counts)
    ]


@analytics_router.get(
    "/kb_network",
    operation_id="analyticsKbNetwork",
    response_model=KbNetwork,
)
async def kb_network(
    query: Annotated[KbNetworkQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology_repository: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> KbNetwork:
    """Return the most mentioned KB entities, and which of them share at least 2 sentences.

    At most 100 edges are returned, those with the most shared sentences. Without a snapshot or KB files, both lists
    are empty.
    """
    ontology = await ontology_repository.get_ontology()
    return await repository.kb_network(query.limit, {node.path: (node.name, node.color) for node in ontology.nodes})


@analytics_router.get(
    "/topic_entity_matrix",
    operation_id="analyticsTopicEntityMatrix",
    response_model=TopicEntityMatrix,
)
async def topic_entity_matrix(
    query: Annotated[TopicEntityMatrixQuery, Query()],
    repository: AnalyticsRepositoryDep,
    _: AuthenticatedUserDep,
) -> TopicEntityMatrix:
    """Return the largest topics, the most mentioned KB entities, and how many sentences each pair shares.

    All lists are empty without a snapshot, without named topics, or without mentioned KB entities.
    """
    return await repository.topic_entity_matrix(query.topics, query.entities)


@analytics_router.get(
    "/entity_counts",
    operation_id="entityCounts",
    response_model=EntityCountResponse,
)
async def entities(
    query: Annotated[EntityCountQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> EntityCountResponse:
    """Return one page of ``(display, value)`` analytics results for ``query.category``."""
    nodes = await ontology.nodes_with_mappings(query.nodes)
    if not nodes:
        return EntityCountResponse(items=[], total=0, total_pages=0, next_cursor=None, previous_cursor=None)
    return await repository.entity_counts(query, nodes)


@analytics_router.get(
    "/entity_co_occurrence",
    operation_id="entityCoOccurrence",
    response_model=EntityCoOccurrenceResponse,
)
async def entity_co_occurrence(
    query: Annotated[EntityCoOccurrenceQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> EntityCoOccurrenceResponse:
    """Return one page of ``(display, value)`` analytics results for ``query.category``."""
    nodes = await ontology.nodes_with_mappings(query.nodes)
    if not nodes:
        return EntityCoOccurrenceResponse(items=[], total=0, total_pages=0, next_cursor=None, previous_cursor=None)
    return await repository.entity_co_occurrence(query, nodes)


@analytics_router.get(
    "/query",
    operation_id="analyticsQuery",
    response_model=AnalyticsResponse,
    responses={404: {"model": ErrorDetail, "description": "Metadata entry not found"}},
)
async def query(
    query: Annotated[AnalyticsQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    metadata: MetadataRepositoryDep,
    _: AuthenticatedUserDep,
) -> AnalyticsResponse:
    """Return one page of ``(display, value)`` analytics results for ``query.category``."""
    nodes = await ontology.nodes_with_mappings(query.nodes) if query.category == "annotation" else []
    resolved_keys: list[str] = []
    if query.category in METADATA_CATEGORIES:
        source = _METADATA_SOURCES[query.category]
        registered = await metadata.types_by_source(source)
        if query.keys is not None:
            resolved_keys = list(dict.fromkeys(query.keys))
            if not set(resolved_keys) <= set(registered):
                raise NotFoundException("Metadata entry not found")
            if query.value == "metadata_value" and any(
                registered[k] not in _NUMERIC_OR_BOOLEAN_TYPES for k in resolved_keys
            ):
                raise UnprocessableEntityException("Metadata value queries require numeric or boolean metadata keys")
        elif query.value == "metadata_value":
            resolved_keys = [k for k, dtype in registered.items() if dtype in _NUMERIC_OR_BOOLEAN_TYPES]
        else:
            resolved_keys = list(registered)
        if not resolved_keys:
            return AnalyticsResponse(items=[], total=0, total_pages=0, next_cursor=None, previous_cursor=None)
    return await repository.query(query, nodes, resolved_keys)


_METADATA_SOURCES = {
    "annotation_metadata": MetadataSource.annotation,
    "sentence_metadata": MetadataSource.sentence,
    "document_metadata": MetadataSource.document,
}
"""The ``global_metadata`` source that each metadata category belongs to."""


@analytics_router.post(
    "/rebuild",
    operation_id="analyticsRebuild",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Job,
    responses={
        403: {"model": ErrorDetail, "description": "Forbidden"},
        409: {"model": ErrorDetail, "description": "A rebuild or job publish holds the analytics lock"},
    },
)
async def rebuild(
    repository: JobRepositoryDep,
    user: AuthenticatedUserDep,
    redis: RedisDep,
) -> Job:
    """Start rebuilding the analytics snapshot from Postgres as an ``analyticsupdate`` job, run in the background."""
    if not user.has_permission(Permissions.analytics.rebuild):
        raise ForbiddenException()
    # The lock is built on the request-scoped RedisDep client and the background task keeps using it after the
    # request ends. This works because RedisAsyncClient uses the shared connection pool, which closing the client
    # does not disconnect.
    lock = redis.lock(ANALYTICS_LOCK_KEY, timeout=LOCK_TIMEOUT, blocking_timeout=0)
    if not await lock.acquire(blocking=False):
        raise ConflictException("An analytics rebuild is already running")
    try:
        request = JobCreateRequest(name=REBUILD_JOB_NAME, type_=JobType.AnalyticsUpdate)
        job = await repository.create(request, user.user_id)
        try:
            await publish_event(
                event_type=EventType.JOB_UPDATE,
                user_id=job.user_id,
                payload=job.model_dump(mode="json"),
                client=redis,
            )
        except Exception:
            logger.warning("Could not publish the event for analytics rebuild job %s", job.id, exc_info=True)
        start_rebuild(job, lock)
    except BaseException:
        await lock.release()
        raise
    return job
