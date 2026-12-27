"""Request and response models for the analytics endpoints (plain Pydantic, no Ibis or DuckDB)."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lang3s.services.common.schemas import PaginatedQuery, PaginatedResponse

METADATA_CATEGORIES: frozenset[str] = frozenset({"annotation_metadata", "sentence_metadata", "document_metadata"})
"""The categories whose items come from metadata keys."""


MAX_METADATA_KEYS = 50
"""The most metadata keys that one analytics query may list in ``keys``."""

MAX_NODES = 25
"""The most ontology nodes that one analytics query may list in ``nodes``."""

_ONTOLOGY_NODE_PATH_PATTERN = r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$"
_ONTOLOGY_NODE_PATH_MAX_LENGTH = 255

type MetadataKey = Annotated[str, Field(min_length=1, max_length=255)]
type OntologyNodePath = Annotated[
    str,
    Field(min_length=1, max_length=_ONTOLOGY_NODE_PATH_MAX_LENGTH, pattern=_ONTOLOGY_NODE_PATH_PATTERN),
]

type QueryCategory = Literal["annotation", "topic", "annotation_metadata", "sentence_metadata", "document_metadata"]
"""Categories supported by the simplified analytics query model."""

type AnalyticsDisplay = Literal[
    "ontology_node",
    "ontology_node_content",
    "normalized_content",
    "topic_name",
    "metadata_name",
    "metadata_value",
    "metadata_name_value",
]
"""What is displayed as each item's label in ``GET /analytics/query``."""

type AnalyticsValue = Literal["mention_count", "sentence_count", "document_count", "metadata_value"]
"""What metric is computed per displayed item in ``GET /analytics/query``."""

type MetadataAggregation = Literal["mean", "sum"]
"""How numeric or boolean metadata values are aggregated per display bucket."""

type EntityCountOrderBy = Literal["mention_count", "sentence_count", "document_count", "mentions_per_document"]
"""What metric is used to order the entity counts in ``GET /analytics/entity_counts``."""

type TypeBreakdownKind = Literal["entity", "event"]
"""Which annotations ``GET /analytics/type_breakdown`` counts."""

MIN_SHARED_SENTENCES = 2
"""The fewest sentences that two entities of ``GET /analytics/kb_network`` must share to be joined."""

MAX_NETWORK_EDGES = 100
"""The most edges that ``GET /analytics/kb_network`` returns."""

QUERY_CATEGORY_DISPLAYS: dict[str, tuple[str, ...]] = {
    "annotation": ("ontology_node", "ontology_node_content", "normalized_content"),
    "topic": ("topic_name",),
    "annotation_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
    "sentence_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
    "document_metadata": ("metadata_value", "metadata_name", "metadata_name_value"),
}
"""Allowed ``display`` values per category; the first is the default."""

QUERY_CATEGORY_VALUES: dict[str, frozenset[str]] = {
    "annotation": frozenset({"mention_count", "sentence_count", "document_count"}),
    "topic": frozenset({"sentence_count", "document_count"}),
    "annotation_metadata": frozenset({"mention_count", "sentence_count", "document_count", "metadata_value"}),
    "sentence_metadata": frozenset({"sentence_count", "document_count", "metadata_value"}),
    "document_metadata": frozenset({"document_count", "metadata_value"}),
}
"""Allowed ``value`` metrics per category."""

QUERY_IMPLEMENTED_CATEGORIES: frozenset[str] = frozenset({"annotation", "topic", *METADATA_CATEGORIES})
"""Categories implemented in ``GET /analytics/query`` so far."""

QUERY_IMPLEMENTED_VALUES: frozenset[str] = frozenset(
    {"mention_count", "sentence_count", "document_count", "metadata_value"}
)
"""Values implemented in ``GET /analytics/query`` so far."""


class EntityCountQuery(PaginatedQuery):
    """Query parameters of ``GET /analytics/entity_counts``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[OntologyNodePath] | None = Field(default=None, max_length=MAX_NODES)
    order_by: EntityCountOrderBy = "mention_count"
    use_kb: bool = False


class EntityCoOccurrenceQuery(PaginatedQuery):
    """Query parameters of ``GET /analytics/entity_co_occurrence``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[OntologyNodePath] | None = Field(default=None, max_length=MAX_NODES)
    use_kb: bool = False


class EntityCountItem(BaseModel):
    """One simplified entity count result row."""

    entity: str
    entity_type: str
    mention_count: int
    sentence_count: int
    document_count: int
    mentions_per_document: float
    kb_id: int | None = Field(default=None, exclude_if=lambda v: v is None)


class EntityCountResponse(PaginatedResponse[EntityCountItem]):
    pass


class EntityCoOccurrenceItem(BaseModel):
    """One simplified entity count result row."""

    term_a: str
    value_a: str
    term_b: str
    value_b: str
    count: int
    npmi: float


class EntityCoOccurrenceResponse(PaginatedResponse[EntityCoOccurrenceItem]):
    pass


class AnalyticsQuery(PaginatedQuery):
    """Query parameters of ``GET /analytics/query``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    category: QueryCategory
    display: AnalyticsDisplay | None = None
    value: AnalyticsValue
    keys: list[MetadataKey] | None = Field(default=None, max_length=MAX_METADATA_KEYS)
    nodes: list[OntologyNodePath] | None = Field(default=None, max_length=MAX_NODES)
    aggregation: MetadataAggregation | None = None

    @model_validator(mode="after")
    def _validate_query(self) -> Self:
        if self.category not in METADATA_CATEGORIES and self.keys is not None:
            raise ValueError(f"keys is not allowed with category {self.category}")
        if self.category != "annotation" and self.nodes is not None:
            raise ValueError(f"nodes is not allowed with category {self.category}")
        if self.value != "metadata_value" and self.aggregation is not None:
            raise ValueError("aggregation is allowed only when value is metadata_value")
        if self.display is not None and self.display not in QUERY_CATEGORY_DISPLAYS[self.category]:
            raise ValueError(f"display {self.display} is not allowed with category {self.category}")
        if self.value not in QUERY_CATEGORY_VALUES[self.category]:
            raise ValueError(f"value {self.value} is not allowed with category {self.category}")
        if self.value not in QUERY_IMPLEMENTED_VALUES:
            raise ValueError(f"value {self.value} is not supported yet")
        if self.category not in QUERY_IMPLEMENTED_CATEGORIES:
            raise ValueError(f"category {self.category} is not supported yet")
        return self

    @property
    def resolved_display(self) -> str:
        """``display``, or the default ``display`` of the category when omitted."""
        return self.display if self.display is not None else QUERY_CATEGORY_DISPLAYS[self.category][0]

    @property
    def resolved_aggregation(self) -> MetadataAggregation:
        """``aggregation``, or ``mean`` when omitted."""
        return self.aggregation if self.aggregation is not None else "mean"


class AnalyticsItem(BaseModel):
    """One simplified analytics result row."""

    display: str
    value: int | float


class AnalyticsResponse(PaginatedResponse[AnalyticsItem]):
    pass


class AnalyticsOverview(BaseModel):
    """Corpus totals of one snapshot generation, returned by ``GET /analytics/overview``."""

    document_count: int
    sentence_count: int
    entity_mention_count: int
    event_mention_count: int
    kb_entity_count: int
    topic_sentence_count: int
    kb_eligible_mention_count: int
    kb_linked_mention_count: int


class TypeBreakdownNode(BaseModel):
    """One ontology node of ``GET /analytics/type_breakdown``, with the mentions mapped directly to it."""

    path: str
    parent_path: str | None
    name: str
    color: str
    mention_count: int


class KbNetworkQuery(BaseModel):
    """Query parameters of ``GET /analytics/kb_network``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=30, ge=5, le=50, description="The most KB entities to return.")


class KbNetworkNode(BaseModel):
    """One KB entity of ``GET /analytics/kb_network``."""

    kb_id: int
    name: str
    ontology_name: str = Field(description="Name of its type, or the last part of the path of a type that is gone.")
    color: str | None = Field(description="Colour name of its type, or null when the type is gone.")
    mention_count: int


class KbNetworkEdge(BaseModel):
    """Two KB entities that share sentences, by ``kb_id``. ``source`` is the lower id."""

    source: int
    target: int
    shared_sentence_count: int


class KbNetwork(BaseModel):
    """The most mentioned KB entities of one snapshot generation, returned by ``GET /analytics/kb_network``."""

    nodes: list[KbNetworkNode] = Field(description="Most mentions first, including entities without edges.")
    edges: list[KbNetworkEdge] = Field(description="Most shared sentences first, only between returned nodes.")


class TopicEntityMatrixQuery(BaseModel):
    """Query parameters of ``GET /analytics/topic_entity_matrix``; unknown parameters are rejected."""

    model_config = ConfigDict(extra="forbid")

    topics: int = Field(default=10, ge=5, le=20, description="The most topics to return.")
    entities: int = Field(default=10, ge=5, le=20, description="The most KB entities to return.")


class TopicEntityMatrixEntity(BaseModel):
    """One KB entity of ``GET /analytics/topic_entity_matrix``."""

    kb_id: int
    name: str


class TopicEntityMatrixCell(BaseModel):
    """The number of distinct sentences that have a topic and mention a KB entity."""

    topic: str
    kb_id: int
    sentence_count: int


class TopicEntityMatrix(BaseModel):
    """Top topics and KB entities of one snapshot generation, returned by ``GET /analytics/topic_entity_matrix``."""

    topics: list[str] = Field(description="Topic names, most sentences first.")
    entities: list[TopicEntityMatrixEntity] = Field(description="Most mentions first.")
    cells: list[TopicEntityMatrixCell] = Field(description="Only pairs that share a sentence, most sentences first.")
