from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from lang3s.nlp.ontology import Ontology, OntologyEntry
from lang3s.nlp.ontology.core import IsolatedOntologyEntry
from lang3s.services.common.db import sync_db_session
from lang3s.services.domain.ontology.models import OntologyModel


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


def db_ontology_provider() -> Ontology:
    with sync_db_session() as session:
        stmt = (
            select(OntologyModel)
            .order_by(func.nlevel(OntologyModel.path))
            .options(selectinload(OntologyModel.mappings))
        )
        models = session.scalars(stmt).all()
        return _build_schema(models)
