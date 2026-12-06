import uuid

from sqlalchemy import exists, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from lang3s.services.common.exceptions import BadDataException, NotFoundException
from lang3s.services.common.text_models import DocumentModel, TextAnnotationModel

from .models import DataType, GlobalMetadataModel, MetadataSource
from .schemas import (
    GlobalMetadata,
    GlobalMetadataAvailable,
    GlobalMetadataAvailableList,
    GlobalMetadataBySource,
    GlobalMetadataLinkedSource,
    GlobalMetadataList,
    GlobalMetadataUpdate,
)


class MetadataRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    def _to_schema(self, model: GlobalMetadataModel) -> GlobalMetadata:
        schema_obj = GlobalMetadata.model_validate(model)
        if model.linked_to:
            schema_obj.linked_to = self._to_schema(model.linked_to)
        return schema_obj

    async def get_all(self) -> GlobalMetadataList:
        r = await self.session.scalars(select(GlobalMetadataModel).options(selectinload(GlobalMetadataModel.linked_to)))
        metadata_obj = [self._to_schema(m) for m in r.all()]
        return GlobalMetadataList(items=metadata_obj)

    async def get_all_by_source(self) -> GlobalMetadataBySource:
        r = await self.get_all()
        by_source = GlobalMetadataBySource(
            documents={},
            sentences={},
            annotations={},
        )
        for entry in r.items:
            if entry.id is None:
                continue
            new_entry = GlobalMetadataLinkedSource(
                id=entry.id,
                name=entry.name,
                source=entry.source,
                links_to_document_id=entry.links_to_document_id,
                links_to_metadata_id=entry.links_to_metadata_id,
                data_type=entry.data_type,
                formatter=entry.formatter,
                linked_source=entry.linked_to.source if entry.linked_to else None,
                linked_name=entry.linked_to.name if entry.linked_to else None,
            )
            if entry.source == MetadataSource.annotation:
                by_source.annotations[entry.name] = new_entry
            elif entry.source == MetadataSource.sentence:
                by_source.sentences[entry.name] = new_entry
            else:
                by_source.documents[entry.name] = new_entry
        return by_source

    async def get_by_id(self, id: uuid.UUID) -> GlobalMetadata:
        r = await self.session.get(GlobalMetadataModel, id)
        if r is None:
            raise NotFoundException()
        return self._to_schema(r)

    async def exists(self, source: MetadataSource, name: str) -> bool:
        """Return whether a ``global_metadata`` entry with this ``source`` and ``name`` exists. Read-only."""
        stmt = select(exists().where(GlobalMetadataModel.source == source, GlobalMetadataModel.name == name))
        return bool(await self.session.scalar(stmt))

    async def types_by_source(self, source: MetadataSource) -> dict[str, DataType]:
        """Return ``{name: data_type}`` for every ``global_metadata`` entry of ``source``, sorted by name. Read-only."""
        stmt = (
            select(GlobalMetadataModel.name, GlobalMetadataModel.data_type)
            .where(GlobalMetadataModel.source == source)
            .order_by(GlobalMetadataModel.name)
        )
        result = await self.session.execute(stmt)
        return {str(name): data_type for name, data_type in result.all()}

    async def delete_by_id(self, id: uuid.UUID) -> bool:
        r = await self.session.get(GlobalMetadataModel, id)
        if r is None:
            raise NotFoundException()
        await self.session.delete(r)
        await self.session.commit()
        return True

    async def update(self, metadata_id: uuid.UUID, item: GlobalMetadataUpdate) -> bool:
        existing_item = await self.session.get(GlobalMetadataModel, metadata_id)
        if existing_item is None:
            raise NotFoundException()
        if item.source is not None:
            existing_item.source = item.source
        if item.name is not None:
            existing_item.name = item.name
        if item.data_type is not None:
            existing_item.data_type = item.data_type
        if "formatter" in item.model_fields_set:
            existing_item.formatter = item.formatter
        if item.links_to_document_id is not None:
            existing_item.links_to_document_id = item.links_to_document_id
        if "links_to_metadata_id" in item.model_fields_set:
            if item.links_to_metadata_id is not None:
                parent = await self.session.get(GlobalMetadataModel, item.links_to_metadata_id)
                if not parent:
                    raise NotFoundException()
                existing_item.linked_to = parent
            else:
                existing_item.linked_to = None

        await self.session.commit()
        return True

    async def add(self, item: GlobalMetadata) -> GlobalMetadata:
        parent = await self._get_or_create(item.linked_to) if item.linked_to else None
        existing_item = await self.session.scalar(
            select(GlobalMetadataModel).filter_by(source=item.source, name=item.name)
        )

        if existing_item:
            raise BadDataException()

        new_item = GlobalMetadataModel(
            **item.model_dump(exclude={"linked_to", "id"}),
            linked_to=parent,
        )
        self.session.add(new_item)
        await self.session.commit()
        await self.session.refresh(new_item)

        return self._to_schema(new_item)

    async def _get_or_create(self, item: GlobalMetadata) -> GlobalMetadataModel:
        if item.id:
            item_model = await self.session.get(GlobalMetadataModel, item.id)
            if not item_model:
                raise NotFoundException()
            return item_model

        parent_of_parent = await self._get_or_create(item.linked_to) if item.linked_to else None

        new_model = GlobalMetadataModel(
            **item.model_dump(exclude={"linked_to", "id"}),
            linked_to=parent_of_parent,
        )

        return new_model

    async def probe(self) -> GlobalMetadataAvailableList:
        existing = {f"{m.source}-{m.name}" for m in (await self.get_all()).items}
        sentence_stmt = (
            select(
                literal(MetadataSource.sentence.value).label("source"),
                func.jsonb_object_keys(TextAnnotationModel.metadata_json).label("key"),
            )
            .distinct()
            .where(TextAnnotationModel.type_ == "sentence")
        )
        annotation_stmt = (
            select(
                literal(MetadataSource.annotation.value).label("source"),
                func.jsonb_object_keys(TextAnnotationModel.metadata_json).label("key"),
            )
            .distinct()
            .where(TextAnnotationModel.type_ != "sentence")
        )
        document_stmt = select(
            literal(MetadataSource.document.value).label("source"),
            func.jsonb_object_keys(DocumentModel.metadata_json).label("key"),
        ).distinct()
        union = sentence_stmt.union_all(annotation_stmt, document_stmt)
        result = await self.session.execute(union)
        filtered = [
            GlobalMetadataAvailable(source=MetadataSource(source), key=key)
            for source, key in result.fetchall()
            if f"{source}-{key}" not in existing
        ]
        return GlobalMetadataAvailableList.model_validate(filtered)
