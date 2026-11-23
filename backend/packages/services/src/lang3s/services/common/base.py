from sqlalchemy import DDL, event

from ..domain.job.models import JobModel  # noqa: F401
from ..domain.metadata.models import GlobalMetadataModel  # noqa: F401
from ..domain.ontology.models import AnnotationOntologyMappingModel, OntologyModel  # noqa: F401
from .base_model import Base
from .text_models import DocumentModel, TextAnnotationModel, TextModel  # noqa: F401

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
