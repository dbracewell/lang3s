import weakref

from lang3s.nlp.schema import Document, Text

from .text_models import DocumentModel, TextAnnotationModel, TextModel


def annotations_to_db(text: Text) -> list[TextAnnotationModel]:
    """Convert a text's annotations to rows, ordered sentences, then non-token spans, then tokens.

    That order avoids ``sentence_id`` foreign key violations on insert.
    """
    models = [
        TextAnnotationModel(
            **annotation.model_dump(exclude_unset=True, exclude={"embedding"}),
            embedding=annotation.embedding,
            cleaned=annotation.cleaned,
            normalized=annotation.normalized,
            mapping=annotation.mapping,
            sentence_id=annotation.sentence_id,
            is_stopword=annotation.is_stopword,
        )
        for annotation in text.annotations
    ]
    models.sort(key=lambda x: 0 if x.type_ == "sentence" else (2 if x.type_ == "token" else 1))
    return models


def document_to_db(document: Document) -> DocumentModel:
    text = TextModel(
        **document.text.model_dump(
            exclude_unset=True,
            exclude={"start", "end", "annotations", "embedding"},
        ),
        embedding=document.text.embedding,
    )
    text.annotations.extend(annotations_to_db(document.text))
    return DocumentModel(
        id=document.id,
        title=document.title,
        metadata_json=document.metadata_json,
        text=text,
    )


def db_to_document(document: DocumentModel) -> Document:
    text: Text = Text(
        id=document.text.id,
        document_id=document.text.document_id,
        content=document.text.content,
        embedding=document.text.embedding.to_numpy(),
        metadata_json=document.text.metadata_json,
        end=0,
        start=0,
    )
    new_doc = Document(
        id=document.id,
        title=document.title,
        metadata_json=document.metadata_json,
        text=text,
    )
    text.document_ref = weakref.ref(new_doc)
    for ta_model in document.text.annotations:
        text.add_annotation(
            id=ta_model.id,
            start=ta_model.start,
            end=ta_model.end,
            embedding=ta_model.embedding.to_numpy(),
            metadata_json=ta_model.metadata_json,
            content=ta_model.content,
            value=ta_model.value,
            type_=ta_model.type_,
            source=ta_model.source,
            sentence_index=ta_model.sentence_index,
        )
    return new_doc
