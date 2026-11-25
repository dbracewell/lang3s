"""Standard metadata keys for documents, tokens, and annotation spans.

Defines constant string identifiers used across `TextAnnotation.metadata_json`
and `Document.metadata_json` dictionaries for morphological features, syntactic dependencies,
coreference links, and semantic event argument roles.
"""

from enum import StrEnum


class Metadata(StrEnum):
    """Recognized keys used for document and annotation metadata dictionaries.

    Includes linguistic tags (POS, lemma, gender, case), syntax heads, coreference links,
    and semantic event argument relationships (agent, patient, time, location).
    """

    LANGUAGE = "language"
    MIME_TYPE = "mime_type"
    PATH = "path"
    LEMMA = "lemma"
    GENDER = "gender"
    NUMBER = "number"
    PERSON = "person"
    PRON_TYPE = "pron_type"
    REFLEX = "reflex"
    CASE = "case"
    POSS = "poss"
    TAG = "tag"
    ENT_TYPE = "ent_type"
    IS_STOPWORD = "is_stopword"
    START_CHAR = "start_char"
    END_CHAR = "end_char"
    HEAD = "head"
    RELATION = "relation"
    WEIGHT = "weight"
    COREF = "coref"
    COREF_TEXT = "coref_text"
    AGENT = "agent"
    AGENT_TEXT = "agent_text"
    AGENT_COREF_TEXT = "agent_coref_text"
    PATIENT = "patient"
    PATIENT_TEXT = "patient_text"
    PATIENT_COREF_TEXT = "patient_coref_text"
    COMPLEMENT = "complement"
    COMPLEMENT_TEXT = "complement_text"
    COMPLEMENT_COREF_TEXT = "complement_coref_text"
    TIME = "time"
    TIME_TEXT = "time_text"
    LOCATION = "location"
    LOCATION_TEXT = "location_text"
    SOURCE = "source"
    KEYWORDS = "keywords"
