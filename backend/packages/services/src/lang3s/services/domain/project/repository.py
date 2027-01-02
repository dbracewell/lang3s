import math
import uuid
from collections.abc import Sequence

from pydantic import TypeAdapter
from sqlalchemy import Row, delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from lang3s.services.common.exceptions import NotFoundException, UnprocessableEntityException
from lang3s.services.common.schemas import PaginatedQuery
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel
from lang3s.services.domain.kb.models import KBEntityModel
from lang3s.services.domain.search.query import SearchQueryError, parse_query
from lang3s.services.domain.search.schemas import (
    DocumentCriterion,
    KBEntityCriterion,
    SimilarDocumentCriterion,
    SimilarSentenceCriterion,
    TextCriterion,
    TopicCriterion,
)
from lang3s.services.domain.topic.models import TopicModel

from .models import ProjectModel
from .schemas import (
    Project,
    ProjectCreateRequest,
    ProjectCriterion,
    ProjectListResponse,
    ProjectSummary,
    ProjectUpdateRequest,
    SavedCriterion,
    SavedDocumentCriterion,
    SavedKBEntityCriterion,
    SavedSentenceCriterion,
)

_saved_criteria: TypeAdapter[list[SavedCriterion]] = TypeAdapter(list[SavedCriterion])
_project_criterion: TypeAdapter[ProjectCriterion] = TypeAdapter(ProjectCriterion)

_UNKNOWN_EXAMPLE = {
    "topic": "The topic does not exist",
    "kb_entity": "The entity does not exist",
    "similar_document": "The document does not exist",
    "similar_sentence": "The sentence does not exist",
}


class ProjectRepository:
    """The projects of users. Every method treats a project of another user as one that does not exist."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def list_projects(self, query: PaginatedQuery, user_id: str) -> ProjectListResponse:
        """Return a page of the user's projects, most recently changed first."""
        is_own = ProjectModel.user_id == user_id
        total = await self.session.scalar(select(func.count()).select_from(ProjectModel).where(is_own)) or 0
        result = await self.session.execute(
            select(
                ProjectModel.id,
                ProjectModel.name,
                ProjectModel.description,
                ProjectModel.created_at,
                ProjectModel.updated_at,
                func.jsonb_array_length(ProjectModel.criteria).label("criteria_count"),
            )
            .where(is_own)
            .order_by(ProjectModel.updated_at.desc(), ProjectModel.id)
            .offset(query.offset)
            .limit(query.limit)
        )
        total_pages = math.ceil(total / query.limit)
        return ProjectListResponse(
            items=[ProjectSummary.model_validate(row) for row in result.all()],
            total=total,
            total_pages=total_pages,
            next_cursor=query.cursor + 1 if query.cursor < total_pages else None,
            previous_cursor=min(query.cursor - 1, total_pages) if query.cursor > 1 and total_pages > 0 else None,
        )

    async def get(self, project_id: uuid.UUID, user_id: str) -> Project:
        """Return a project with the current ids and names of its criteria, without saving them.

        Raises:
            NotFoundException: If the user has no such project.
        """
        project = await self._load(project_id, user_id)
        saved = _saved_criteria.validate_python(project.criteria)
        return _to_schema(project, saved, await self._find_current(saved))

    async def create(self, request: ProjectCreateRequest, user_id: str) -> Project:
        """Save a new project.

        Raises:
            UnprocessableEntityException: If a criterion has a syntax error or its example does not exist.
        """
        saved, current = await self._check(request.criteria)
        project = ProjectModel(
            user_id=user_id,
            name=request.name,
            description=request.description,
            criteria=_saved_criteria.dump_python(saved, mode="json"),
        )
        self.session.add(project)
        await self.session.commit()
        return _to_schema(project, saved, current)

    async def update(self, project_id: uuid.UUID, user_id: str, request: ProjectUpdateRequest) -> Project:
        """Change the fields of a project that are set in ``request``.

        Raises:
            NotFoundException: If the user has no such project.
            UnprocessableEntityException: If a criterion has a syntax error, or if its example does not exist and it is
                not in the project yet.
        """
        project = await self._load(project_id, user_id, for_update=True)
        saved = _saved_criteria.validate_python(project.criteria)
        if "criteria" in request.model_fields_set:
            saved, current = await self._check(request.criteria, saved)
            project.criteria = _saved_criteria.dump_python(saved, mode="json")
        else:
            current = await self._find_current(saved)
        if "name" in request.model_fields_set:
            project.name = request.name
        if "description" in request.model_fields_set:
            project.description = request.description
        await self.session.commit()
        return _to_schema(project, saved, current)

    async def delete(self, project_id: uuid.UUID, user_id: str) -> None:
        """Delete a project.

        Raises:
            NotFoundException: If the user has no such project.
        """
        deleted_id = await self.session.scalar(
            delete(ProjectModel)
            .where(ProjectModel.id == project_id, ProjectModel.user_id == user_id)
            .returning(ProjectModel.id)
        )
        if deleted_id is None:
            raise NotFoundException()
        await self.session.commit()

    async def _load(self, project_id: uuid.UUID, user_id: str, *, for_update: bool = False) -> ProjectModel:
        """Return the project, locked until the end of the transaction if ``for_update``."""
        statement = select(ProjectModel).where(ProjectModel.id == project_id, ProjectModel.user_id == user_id)
        if for_update:
            statement = statement.with_for_update()
        project = await self.session.scalar(statement)
        if project is None:
            raise NotFoundException()
        return project

    async def _check(
        self, criteria: Sequence[DocumentCriterion], already_saved: Sequence[SavedCriterion] = ()
    ) -> tuple[list[SavedCriterion], list[SavedCriterion | None]]:
        """Return the criteria to save, and the result of ``_find_current`` for them.

        An example that is in ``already_saved`` may be missing, and then keeps the values that were saved.

        Raises:
            UnprocessableEntityException: If a criterion has a syntax error or its example does not exist.
        """
        saved_by_key = {_example_key(each): each for each in already_saved if not isinstance(each, TextCriterion)}
        known = [
            saved.model_copy(update={"required": each.required})
            if (saved := saved_by_key.get(_example_key(each))) is not None
            else None
            for each in criteria
        ]
        current = await self._find_current([saved or each for saved, each in zip(known, criteria, strict=True)])
        to_save: list[SavedCriterion] = []
        for position, (criterion, found, saved) in enumerate(zip(criteria, current, known, strict=True)):
            if isinstance(criterion, TextCriterion):
                _check_syntax(criterion, position)
            value = found or saved
            if value is None:
                raise UnprocessableEntityException(f"criteria[{position}]: {_UNKNOWN_EXAMPLE[criterion.type]}")
            to_save.append(value)
        return to_save, current

    async def _find_current(
        self, criteria: Sequence[DocumentCriterion | SavedCriterion]
    ) -> list[SavedCriterion | None]:
        """Return each criterion with the current id and values of its example, or None if that does not exist.

        If the id of a saved criterion is gone, its example is looked up by the saved values.
        """
        topics = await self._find_topics([each for each in criteria if isinstance(each, TopicCriterion)])
        entities = await self._find_entities([each for each in criteria if isinstance(each, KBEntityCriterion)])
        titles = await self._find_titles([each for each in criteria if isinstance(each, SimilarDocumentCriterion)])
        sentences = await self._find_sentences(
            [each for each in criteria if isinstance(each, SimilarSentenceCriterion)]
        )

        def current(criterion: DocumentCriterion | SavedCriterion) -> SavedCriterion | None:
            match criterion:
                case TextCriterion():
                    return criterion
                case TopicCriterion():
                    return criterion if criterion.name in topics else None
                case KBEntityCriterion():
                    if (entity := entities.get(criterion.kb_entity_id)) is None:
                        return None
                    return SavedKBEntityCriterion(
                        type=criterion.type,
                        required=criterion.required,
                        kb_entity_id=entity.id,
                        name=entity.canonical_name,
                        ontology_path=entity.ontology_path,
                    )
                case SimilarDocumentCriterion():
                    if (title := titles.get(criterion.document_id)) is None:
                        return None
                    return SavedDocumentCriterion(
                        type=criterion.type,
                        required=criterion.required,
                        document_id=criterion.document_id,
                        name=title,
                    )
                case SimilarSentenceCriterion():
                    if (sentence := sentences.get(criterion.sentence_id)) is None:
                        return None
                    return SavedSentenceCriterion(
                        type=criterion.type,
                        required=criterion.required,
                        sentence_id=sentence.id,
                        document_id=sentence.document_id,
                        name=sentence.content,
                    )

        return [current(each) for each in criteria]

    async def _find_topics(self, criteria: Sequence[TopicCriterion]) -> set[str]:
        """Return the names of the topics that exist."""
        if not criteria:
            return set()
        names = {each.name for each in criteria}
        return set(await self.session.scalars(select(TopicModel.name).where(TopicModel.name.in_(names)).distinct()))

    async def _find_titles(self, criteria: Sequence[SimilarDocumentCriterion]) -> dict[str, str]:
        """Return the titles of the documents that exist, by document id."""
        if not criteria:
            return {}
        ids = {each.document_id for each in criteria}
        result = await self.session.execute(
            select(DocumentModel.id, DocumentModel.title).where(DocumentModel.id.in_(ids))
        )
        return {id_: title for id_, title in result.all()}

    async def _find_entities(self, criteria: Sequence[KBEntityCriterion]) -> dict[int, Row[int, str, str]]:
        """Return the entities that exist or are found again, by the id in the criterion."""
        if not criteria:
            return {}
        statement = select(KBEntityModel.id, KBEntityModel.canonical_name, KBEntityModel.ontology_path)
        ids = {each.kb_entity_id for each in criteria}
        found: dict[int, Row[int, str, str]] = {
            row.id: row for row in await self.session.execute(statement.where(KBEntityModel.id.in_(ids)))
        }
        gone = {
            each.kb_entity_id: (each.name, each.ontology_path)
            for each in criteria
            if isinstance(each, SavedKBEntityCriterion) and each.kb_entity_id not in found
        }
        if gone:
            result = await self.session.execute(
                statement.where(
                    tuple_(KBEntityModel.canonical_name, KBEntityModel.ontology_path).in_(set(gone.values()))
                ).order_by(KBEntityModel.mention_count.desc(), KBEntityModel.id)
            )
            best: dict[tuple[str, str], Row[int, str, str]] = {}
            for row in result:
                best.setdefault((row.canonical_name, row.ontology_path), row)
            found.update({id_: best[values] for id_, values in gone.items() if values in best})
        return found

    async def _find_sentences(self, criteria: Sequence[SimilarSentenceCriterion]) -> dict[str, Row[str, str, str]]:
        """Return the sentences that exist or are found again, by the id in the criterion."""
        if not criteria:
            return {}
        statement = select(TextAnnotationModel.id, TextAnnotationModel.document_id, TextAnnotationModel.content).where(
            TextAnnotationModel.type_ == "sentence"
        )
        ids = {each.sentence_id for each in criteria}
        found: dict[str, Row[str, str, str]] = {
            row.id: row for row in await self.session.execute(statement.where(TextAnnotationModel.id.in_(ids)))
        }
        gone = {
            each.sentence_id: (each.document_id, each.name)
            for each in criteria
            if isinstance(each, SavedSentenceCriterion) and each.sentence_id not in found
        }
        if gone:
            # The index on the document finds the few rows to compare. No index supports equal content.
            result = await self.session.execute(
                statement.where(
                    TextAnnotationModel.document_id.in_({document_id for document_id, _ in gone.values()}),
                    TextAnnotationModel.content.in_({text for _, text in gone.values()}),
                ).order_by(TextAnnotationModel.start, TextAnnotationModel.id)
            )
            first: dict[tuple[str, str], Row[str, str, str]] = {}
            for row in result:
                first.setdefault((row.document_id, row.content), row)
            found.update({id_: first[values] for id_, values in gone.items() if values in first})
        return found


def _example_key(criterion: DocumentCriterion | SavedCriterion) -> tuple[str, str | int]:
    """The type of a criterion, and the id of its example or its text."""
    match criterion:
        case TextCriterion():
            return criterion.type, criterion.q
        case TopicCriterion():
            return criterion.type, criterion.name
        case KBEntityCriterion():
            return criterion.type, criterion.kb_entity_id
        case SimilarDocumentCriterion():
            return criterion.type, criterion.document_id
        case SimilarSentenceCriterion():
            return criterion.type, criterion.sentence_id


def _check_syntax(criterion: TextCriterion, position: int) -> None:
    try:
        parse_query(criterion.q)
    except SearchQueryError as error:
        raise UnprocessableEntityException(f"criteria[{position}]: {error}") from error


def _to_schema(
    project: ProjectModel, saved: Sequence[SavedCriterion], current: Sequence[SavedCriterion | None]
) -> Project:
    """Show the ``current`` criteria, and the ``saved`` one where that is None."""
    return Project(
        id=project.id,
        name=project.name,
        description=project.description,
        created_at=project.created_at,
        updated_at=project.updated_at,
        criteria_count=len(saved),
        criteria=[
            _to_project_criterion(found or stored, is_missing=found is None)
            for stored, found in zip(saved, current, strict=True)
        ],
    )


def _to_project_criterion(criterion: SavedCriterion, is_missing: bool) -> ProjectCriterion:
    name = criterion.q if isinstance(criterion, TextCriterion) else criterion.name
    return _project_criterion.validate_python({**criterion.model_dump(), "name": name, "missing": is_missing})
