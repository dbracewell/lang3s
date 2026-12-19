"""Helper utilities and ontology filters for coreference resolution."""

from lang3s.nlp.ontology import Ontology, get_ontology
from lang3s.nlp.schema import TextAnnotation

# Ontology concept paths that should not participate in coreference resolution
# (e.g. dates, times, numerical quantities, monetary values).
NO_COREF_ONTOLOGY_TYPES = {
    "ALL",
    "ALL.Entity.Abstract.Temporal_And_Occurrence",
    "ALL.Entity.Abstract.Temporal_And_Occurrence.Date",
    "ALL.Entity.Abstract.Temporal_And_Occurrence.Time",
    "ALL.Entity.Abstract.Value_And_Quantification",
    "ALL.Entity.Abstract.Value_And_Quantification.Cardinal",
    "ALL.Entity.Abstract.Value_And_Quantification.Money",
    "ALL.Entity.Abstract.Value_And_Quantification.Ordinal",
    "ALL.Entity.Abstract.Value_And_Quantification.Quantity",
    "ALL.Entity.Abstract.Value_And_Quantification.Percent",
}


def should_perform_coref(mention: TextAnnotation) -> bool:
    """Return whether an entity mention has an eligible ontology type for coreference.

    Filters out non-entity annotations, concepts that do not belong to the Entity
    hierarchy, and abstract quantification/temporal types (dates, times, currency).

    Args:
        mention: A candidate TextAnnotation.

    Returns:
        True if the mention is eligible for coreference clustering, False otherwise.
    """
    if mention.type_ != "entity":
        return False
    ontology_type = get_ontology().get_ontology_concept_for_mapping(mention.mapping)
    if ontology_type is None:
        return False
    if not Ontology.is_ontology_type(ontology_type, "Entity"):
        return False
    if ontology_type in NO_COREF_ONTOLOGY_TYPES:
        return False
    return True
