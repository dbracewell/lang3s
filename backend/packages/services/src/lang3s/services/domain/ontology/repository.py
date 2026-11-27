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
from lang3s.services.domain.ontology.models import OntologyModel
from lang3s.services.domain.ontology.schemas import OntologyConceptCreate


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


def db_ontology_provider() -> Ontology:
    with sync_db_session() as session:
        stmt = (
            select(OntologyModel)
            .order_by(func.nlevel(OntologyModel.path))
            .options(selectinload(OntologyModel.mappings))
        )
        models = session.scalars(stmt).all()
        return _build_schema(models)
