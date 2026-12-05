from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy_utils import Ltree

from lang3s.nlp.ontology import Ontology, OntologyEntry
from lang3s.nlp.ontology.core import IsolatedOntologyEntry
from lang3s.services.common.db import sync_db_session
from lang3s.services.common.exceptions import ConflictException, NotFoundException
from lang3s.services.domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel
from lang3s.services.domain.ontology.schemas import (
    MappingNode,
    OntologyConceptCreate,
    OntologyConceptUpdate,
    OntologyNodeMapping,
)

# Transaction-scoped advisory lock key that serialises concurrent mapping writes.
MAPPING_LOCK_KEY = 0x4C334D41


def _build_schema(models: Sequence[OntologyModel]) -> Ontology:
    ontology_root: OntologyEntry | None = None
    sorted_models = sorted(models, key=lambda m: len(m.path.path.split(".")))
    flat_nodes = [IsolatedOntologyEntry.model_validate(node) for node in sorted_models]
    rooted_nodes = [OntologyEntry(**node.model_dump()) for node in flat_nodes]
    schema_map: dict[int, OntologyEntry] = {node.id: node for node in rooted_nodes}  # type:ignore

    for node in rooted_nodes:
        if node.parent_id is not None:
            parent = schema_map.get(node.parent_id)
            if parent is None:
                raise ValueError(f"Missing parent node with id={node.parent_id} for ontology node {node.name}")
            parent.children.append(node)
            node.parent_node = parent
        elif ontology_root is None:
            ontology_root = node
        else:
            raise ValueError("Invalid state more than one root in the Ontology")

    return Ontology(root=ontology_root or OntologyEntry.root())


class OntologyRepository:
    def __init__(self, session: AsyncSession):
        self.session: AsyncSession = session

    async def get_ontology(self) -> Ontology:
        stmt = (
            select(OntologyModel)
            .order_by(func.nlevel(OntologyModel.path))
            .options(selectinload(OntologyModel.mappings))
        )
        result = await self.session.scalars(stmt)
        _ontology = _build_schema(result.all())
        return _ontology

    async def mapping_nodes(self) -> list[MappingNode]:
        """Return every annotation mapping with the ID and path of the ontology node it is mapped to."""
        stmt = select(
            AnnotationOntologyMappingModel.mapping,
            OntologyModel.id,
            OntologyModel.path,
        ).join(OntologyModel, AnnotationOntologyMappingModel.ontology_id == OntologyModel.id)
        result = await self.session.execute(stmt)
        return [MappingNode(mapping.lower(), node_id, str(path)) for mapping, node_id, path in result.all()]

    async def nodes_with_mappings(self) -> list[OntologyNodeMapping]:
        """Return every ontology node once per annotation mapping, or once with a ``None`` mapping if it has none.

        Mappings are lower-cased and paths are plain strings, so the rows can be used outside the session.
        """
        stmt = select(
            OntologyModel.id,
            OntologyModel.path,
            OntologyModel.name,
            AnnotationOntologyMappingModel.mapping,
        ).outerjoin(AnnotationOntologyMappingModel, AnnotationOntologyMappingModel.ontology_id == OntologyModel.id)
        result = await self.session.execute(stmt)
        return [
            OntologyNodeMapping(node_id, str(path), name, mapping.lower() if mapping is not None else None)
            for node_id, path, name, mapping in result.all()
        ]

    async def subtree_mappings(self, path: str) -> list[str] | None:
        """Return the annotation mappings of the ontology node at ``path`` and of every descendant.

        Returns:
            The mappings, empty when nothing is mapped in the subtree, or ``None`` when no node has that path.
        """
        stmt = (
            select(OntologyModel.id, AnnotationOntologyMappingModel.mapping)
            .outerjoin(AnnotationOntologyMappingModel, AnnotationOntologyMappingModel.ontology_id == OntologyModel.id)
            .where(OntologyModel.path.descendant_of(Ltree(path)))
        )
        rows = (await self.session.execute(stmt)).all()
        if not rows:
            return None
        return [mapping.lower() for _, mapping in rows if mapping is not None]

    async def name_exists(self, name: str) -> bool:
        stmt = select(OntologyModel.name).where(OntologyModel.name == name)
        r = await self.session.scalar(stmt)
        return r is not None

    async def create_concept(self, data: OntologyConceptCreate) -> IsolatedOntologyEntry:
        parent = await self.session.get(OntologyModel, data.parent_id, with_for_update=True)
        if parent is None:
            raise NotFoundException("Parent concept not found")
        if await self.name_exists(data.name):
            raise ConflictException("A concept with this name already exists")

        model = OntologyModel(
            parent_id=parent.id,
            name=data.name,
            description=data.description,
            color=parent.color,
            path=Ltree(f"{parent.path}.{data.name}"),
            properties={},
        )
        self.session.add(model)
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise ConflictException("A concept with this name already exists") from None
        await self.session.refresh(model)
        return IsolatedOntologyEntry.model_validate(model)

    async def delete_concept(self, concept_id: int) -> None:
        concept = await self.session.get(OntologyModel, concept_id, with_for_update=True)
        if concept is None:
            raise NotFoundException("Concept not found")
        if concept.parent_id is None:
            raise ConflictException("The root concept cannot be deleted")
        stmt = select(OntologyModel.id).where(OntologyModel.parent_id == concept_id).limit(1)
        if await self.session.scalar(stmt) is not None:
            raise ConflictException("This concept has child concepts")
        await self.session.delete(concept)
        await self.session.commit()

    async def update_concept(self, concept_id: int, data: OntologyConceptUpdate) -> IsolatedOntologyEntry:
        concept = await self.session.get(OntologyModel, concept_id, with_for_update=True)
        if concept is None:
            raise NotFoundException("Concept not found")

        # A field left out of the request is None; an explicit null is rejected by the schema.
        mapping = data.mapping
        if mapping:
            await self.session.execute(select(func.pg_advisory_xact_lock(MAPPING_LOCK_KEY)))
            stmt = (
                select(AnnotationOntologyMappingModel.mapping)
                .where(
                    AnnotationOntologyMappingModel.mapping.in_(mapping),
                    AnnotationOntologyMappingModel.ontology_id != concept_id,
                )
                .limit(1)
            )
            if await self.session.scalar(stmt) is not None:
                raise ConflictException("A mapping is already used by another concept")

        if data.color is not None:
            concept.color = data.color
        if data.properties is not None:
            path = str(concept.path)
            concept.properties = {
                key: prop.model_dump(mode="json", exclude_none=True, exclude={"definedBy"})
                for key, prop in data.properties.items()
                if not prop.definedBy or prop.definedBy == path
            }
        if mapping is not None:
            existing = {m.mapping: m for m in concept.mappings}
            concept.mappings = [
                existing.get(m) or AnnotationOntologyMappingModel(mapping=m, ontology_id=concept.id) for m in mapping
            ]

        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            raise ConflictException("A mapping is already used by another concept") from None
        await self.session.refresh(concept)
        return IsolatedOntologyEntry.model_validate(concept)


def db_ontology_provider() -> Ontology:
    with sync_db_session() as session:
        stmt = (
            select(OntologyModel)
            .order_by(func.nlevel(OntologyModel.path))
            .options(selectinload(OntologyModel.mappings))
        )
        models = session.scalars(stmt).all()
        return _build_schema(models)
