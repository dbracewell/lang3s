import asyncio
from collections.abc import Sequence

from lang3s.data.models import OntologyModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from lang3s.nlp.ontology import Ontology, OntologyEntry
from lang3s.nlp.ontology.core import IsolatedOntologyEntry

_ontology: Ontology | None = None
_lock = asyncio.Lock()


def _build_schema(models: Sequence[OntologyModel]) -> Ontology:
    ontology_root: OntologyEntry | None = None
    sorted_models = sorted(models, key=lambda m: len(m.path.path.split(".")))
    flat_nodes = [IsolatedOntologyEntry.model_validate(node) for node in sorted_models]
    rooted_nodes = [OntologyEntry(**node.model_dump()) for node in flat_nodes]
    schema_map: dict[int, OntologyEntry] = {node.id: node for node in rooted_nodes}  # type:ignore

    for node in rooted_nodes:
        if node.parent_id:
            schema_map[node.parent_id].children.append(node)
            node.parent_node = schema_map[node.parent_id]
        elif ontology_root is None:
            ontology_root = node
        else:
            raise ValueError("Invalid state more than one root in the Ontology")

    return Ontology(root=ontology_root or OntologyEntry.root())


class OntologyRepository:
    def __init__(self, session: AsyncSession):
        self.session: AsyncSession = session

    async def get_ontology(self, refresh: bool = False) -> Ontology:
        global _ontology
        async with _lock:
            if refresh or _ontology is None:
                stmt = (
                    select(OntologyModel)
                    .order_by(func.nlevel(OntologyModel.path))
                    .options(selectinload(OntologyModel.mappings))
                )
                result = await self.session.scalars(stmt)
                _ontology = _build_schema(result.all())
            return _ontology
