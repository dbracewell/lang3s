"""Standalone cross-document coreference engine for Knowledge Base entity resolution.

Lightweight package (stdlib + pydantic + ``lang3s.nlp.ontology.core``) so importing it loads no
heavy ML libraries.
"""

from ._blocking import (
    extract_acronym,
    generate_blocking_keys,
    generate_blocking_keys_for_aliases,
    normalize_surface_form,
    select_canonical_name,
)
from ._models import DocEntityProfile, KBCandidate, KBMentionLink, KBResolutionResult
from ._profiles import extract_doc_entity_profiles
from ._resolver import CandidateLookup, CrossDocResolver

__all__ = [
    "CandidateLookup",
    "CrossDocResolver",
    "DocEntityProfile",
    "KBCandidate",
    "KBMentionLink",
    "KBResolutionResult",
    "extract_acronym",
    "extract_doc_entity_profiles",
    "generate_blocking_keys",
    "generate_blocking_keys_for_aliases",
    "normalize_surface_form",
    "select_canonical_name",
]
