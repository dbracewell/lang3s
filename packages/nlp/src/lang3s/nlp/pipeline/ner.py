from shortuuid import uuid

from lang3s.nlp.language import get_language
from lang3s.nlp.schema import AnnotationTypes

from .typedefs import Document


def ner_pipeline_step(doc: Document) -> None:
    language = get_language(doc.language)
    for token in doc.text.tokens:
        if language.is_person_pronoun(token):
            doc.text.add_annotation(
                content=token.content,
                start=token.start,
                end=token.end,
                type_=AnnotationTypes.ENTITY,
                embedding=None,
                id=uuid(),
                source="ner",
                sentence_index=token.sentence_index,
                value="PERSON",
            )


def coref_pipeline_step(doc: Document) -> None:
    pass
