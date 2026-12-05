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
)
from lang3s.services.common.permissions import Permissions
from lang3s.services.common.security import AuthenticatedUserDep
from lang3s.services.domain.job.repository import JobRepository
from lang3s.services.domain.job.router import get_jobs_repository
from lang3s.services.domain.metadata.models import MetadataSource
from lang3s.services.domain.metadata.repository import MetadataRepository
from lang3s.services.domain.metadata.router import MetadataRepositoryDep
from lang3s.services.domain.ontology.repository import OntologyRepository
from lang3s.services.domain.ontology.router import OntologyRepositoryDep

from .rebuild import ANALYTICS_LOCK_KEY, LOCK_TIMEOUT, REBUILD_JOB_NAME, start_rebuild
from .repository import AnalyticsRepository, get_analytics_repository
from .schemas import (
    AnnotationCooccurrenceQuery,
    AnnotationCooccurrenceResponse,
    AnnotationCountsQuery,
    AnnotationCountsResponse,
    AnnotationFilter,
    CategorySpec,
    CooccurrenceQuery,
    CooccurrenceResponse,
    CountsQuery,
    CountsResponse,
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


@analytics_router.get(
    "/counts",
    operation_id="analyticsCounts",
    response_model=CountsResponse,
    responses={404: {"model": ErrorDetail, "description": "Ontology node or metadata entry not found"}},
)
async def counts(
    query: Annotated[CountsQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    metadata: MetadataRepositoryDep,
    _: AuthenticatedUserDep,
) -> CountsResponse:
    """Return one page of counts per item of ``query.category``, counting ``query.unit``."""
    # Documents are shared by all account holders, so any authenticated user may read the counts.
    # The ontology (only for category ``node``) and the metadata entry are read from the database before the DuckDB
    # query starts.
    nodes = await ontology.nodes_with_mappings() if query.category == "node" else []
    if query.nodes is not None and not set(query.nodes) <= {node.path for node in nodes}:
        raise NotFoundException("Ontology node not found")
    await _check_metadata_key(query, metadata)
    return await repository.counts(query, nodes)


@analytics_router.get(
    "/cooccurrence",
    operation_id="analyticsCooccurrence",
    response_model=CooccurrenceResponse,
    responses={404: {"model": ErrorDetail, "description": "Ontology node or metadata entry not found"}},
)
async def cooccurrence(
    query: Annotated[CooccurrenceQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    metadata: MetadataRepositoryDep,
    _: AuthenticatedUserDep,
) -> CooccurrenceResponse:
    """Return one page of each axis, counting ``query.unit``, and the co-occurrence cells between the two pages."""
    # Documents are shared by all account holders, so any authenticated user may read the co-occurrences.
    # The ontology (only when an axis has category ``node``) and the metadata entries are read from the database
    # before the DuckDB query starts.
    uses_nodes = "node" in (query.row_category, query.col_category)
    nodes = await ontology.nodes_with_mappings() if uses_nodes else []
    wanted = {*(query.row_nodes or []), *(query.col_nodes or [])}
    if not wanted <= {node.path for node in nodes}:
        raise NotFoundException("Ontology node not found")
    await _check_metadata_key(query.row_spec, metadata)
    await _check_metadata_key(query.col_spec, metadata)
    return await repository.cooccurrence(query, nodes)


_METADATA_SOURCES = {
    "annotation_metadata": MetadataSource.annotation,
    "sentence_metadata": MetadataSource.sentence,
    "document_metadata": MetadataSource.document,
}
"""The ``global_metadata`` source that the ``key`` of each metadata category must belong to."""


async def _check_metadata_key(spec: CategorySpec, metadata: MetadataRepository) -> None:
    """Check that the ``key`` of a metadata ``spec`` names a ``global_metadata`` entry of the category's source.

    Other categories are not checked and read nothing.

    Raises:
        NotFoundException: If no such entry exists.
    """
    source = _METADATA_SOURCES.get(spec.category)
    if source is None or spec.key is None:
        return
    if not await metadata.exists(source, spec.key):
        raise NotFoundException("Metadata entry not found")


@analytics_router.get(
    "/annotations/counts",
    operation_id="analyticsAnnotationCounts",
    response_model=AnnotationCountsResponse,
    responses={404: {"model": ErrorDetail, "description": "Ontology node not found"}},
)
async def annotation_counts(
    query: Annotated[AnnotationCountsQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> AnnotationCountsResponse:
    # Documents are shared by all account holders, so any authenticated user may read the counts.
    # The ontology is read from the database before the DuckDB query starts, and only when ``node`` is requested
    # (as a filter, a group, or both).
    node_mappings = await _node_mappings(query, ontology)
    mapping_nodes = await ontology.mapping_nodes() if "node" in query.group_by else []
    return await repository.annotation_counts(query, mapping_nodes, node_mappings=node_mappings)


@analytics_router.get(
    "/annotations/cooccurrence",
    operation_id="analyticsAnnotationCooccurrence",
    response_model=AnnotationCooccurrenceResponse,
    responses={404: {"model": ErrorDetail, "description": "Ontology node not found"}},
)
async def annotation_cooccurrence(
    query: Annotated[AnnotationCooccurrenceQuery, Query()],
    repository: AnalyticsRepositoryDep,
    ontology: OntologyRepositoryDep,
    _: AuthenticatedUserDep,
) -> AnnotationCooccurrenceResponse:
    # Documents are shared by all account holders, so any authenticated user may read the co-occurrences.
    node_mappings = await _node_mappings(query, ontology)
    return await repository.annotation_cooccurrence(
        query,
        node_mappings=node_mappings,
    )


async def _node_mappings(query: AnnotationFilter, ontology: OntologyRepository) -> list[str] | None:
    """Resolve ``query.node`` to the mappings of its ontology subtree, or ``None`` when no node filter is set.

    Raises:
        NotFoundException: If ``query.node`` names no ontology node.
    """
    if query.node is None:
        return None
    node_mappings = await ontology.subtree_mappings(query.node)
    if node_mappings is None:
        raise NotFoundException("Ontology node not found")
    return node_mappings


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
