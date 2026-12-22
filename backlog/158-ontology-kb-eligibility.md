status: approved
approved_by: David Bracewell
approved_hash: bdb49c49b6ef491ad0dccc85bd2866c954a9ae6c29df45ece147dcb881801367

# 158 ontology KB eligibility property
Depends on: none

## User story
As an ontology administrator, I want an inheritable `includeInKb` property on ontology concepts so that the Knowledge Base only tracks referential entity types and I can adjust inclusion as the ontology evolves.

## Acceptance criteria
- [ ] `entity_ontology.json` defines the inheritable boolean property `includeInKb` (`dataType: "boolean"`, `inherit: true`, `display: true`) with `value: true` on `Person`, `Spatial_Geographic`, `Artifact`, `Social_And_Collective`, `Work_Of_Art`, `Law`, and `Handle`, and `value: false` on `Entity` (so non-referential branches such as `Temporal_And_Occurrence`, `Value_And_Quantification`, `Language`, `Tag`, and `Locator` inherit `false` unless overridden).
- [ ] `Ontology.is_kb_eligible(ont_type: str) -> bool` in `lang3s.nlp.ontology.core` resolves `ont_type` by path or name and returns `True` only when the node's effective (own or inherited) `includeInKb` property has `dataType == "boolean"` and `value is True`. Unknown paths or names return `False`.
- [ ] Child nodes override inherited `includeInKb` values cleanly: setting `includeInKb: false` on a descendant of an included branch makes `is_kb_eligible` return `False` for that descendant and its children while leaving siblings unaffected.
- [ ] An Alembic migration backfills `includeInKb` onto existing `ontology` rows matching the seeded defaults without overwriting any node that already has an explicit `includeInKb` property set.
- [ ] Editing `includeInKb` through `PATCH /ontology/concepts/{concept_id}` persists normally and is reflected by `db_ontology_provider()` and `Ontology.is_kb_eligible()`.
- [ ] Unit tests cover inheritance, child overrides, unknown types, and the seeded `json_ontology_provider()` defaults (verifying `Person`, `Organization`, `Geo_Political_Entity`, `Product`, `Work_Of_Art`, `Law`, and `Handle` are eligible, while `Date`, `Money`, `Cardinal`, `Tag`, `Locator`, and verb branches are not).

## Out of scope
- Triggering an automatic KB rebuild when `includeInKb` is edited (handled manually via story 161).
- Creating KB database tables or cross-document coreference logic.
