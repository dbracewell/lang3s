from sqlalchemy import DDL, event

from .base import Base
from .ontology import AnnotationOntologyMappingModel, OntologyModel
from .text import DocumentModel, TextAnnotationModel, TextModel

create_jsonb_array_func = DDL("""
    CREATE OR REPLACE FUNCTION jsonb_array_to_text_array(_js jsonb)
        RETURNS text[]
        LANGUAGE sql
        IMMUTABLE PARALLEL SAFE AS
    $$
    SELECT ARRAY(SELECT jsonb_array_elements_text(_js));
    $$;
""")

event.listen(Base.metadata, "before_create", create_jsonb_array_func)


__all__ = [
    "Base",
    "DocumentModel",
    "TextModel",
    "TextAnnotationModel",
    "OntologyModel",
    "AnnotationOntologyMappingModel",
]
