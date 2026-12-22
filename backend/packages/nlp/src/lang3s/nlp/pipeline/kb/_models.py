"""Pydantic models for document entity profiles, KB candidates, and resolution results."""

from __future__ import annotations

from pydantic import BaseModel, Field


class DocEntityProfile(BaseModel):
    """Document-level entity profile aggregated from one in-doc coreference cluster."""

    document_id: str
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    alias_counts: dict[str, int] = Field(default_factory=dict)
    ontology_path: str
    mention_ids: list[str] = Field(default_factory=list)
    embedding: list[float] = Field(default_factory=list)
    genders: list[str] = Field(default_factory=list)


class KBCandidate(BaseModel):
    """Knowledge Base entity candidate used for cross-document coreference scoring and updates."""

    id: int | str
    canonical_name: str
    ontology_path: str
    aliases: list[str] = Field(default_factory=list)
    alias_counts: dict[str, int] = Field(default_factory=dict)
    type_counts: dict[str, int] = Field(default_factory=dict)
    embedding: list[float] = Field(default_factory=list)
    cluster_count: int = 1
    mention_count: int = 0
    blocking_keys: list[str] = Field(default_factory=list)
    genders: list[str] = Field(default_factory=list)


class KBMentionLink(BaseModel):
    """Link from an individual document annotation to a resolved KB entity."""

    annotation_id: str
    document_id: str
    kb_entity_id: int | str
    confidence: float


class KBResolutionResult(BaseModel):
    """Incremental resolution output for a batch of document entity profiles."""

    created: list[KBCandidate] = Field(default_factory=list)
    updated: list[KBCandidate] = Field(default_factory=list)
    links: list[KBMentionLink] = Field(default_factory=list)
