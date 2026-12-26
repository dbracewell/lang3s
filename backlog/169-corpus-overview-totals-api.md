status: approved
approved_by: David Bracewell
approved_hash: 8f4b9b7586a255b4b97760b76bd4f6da4f31699d17136f44e8fca5073991cacd

# 169 Corpus overview totals API
Depends on: none

## User story
As an analyst, I want one endpoint that returns the size and annotation coverage of the corpus so that the entry page can tell me how much data there is and how much of it is analysed.

## Acceptance criteria
- [ ] `GET /analytics/overview` (operation_id `analyticsOverview`) returns the integers `document_count`, `sentence_count`, `entity_mention_count`, `event_mention_count`, `kb_entity_count`, `topic_sentence_count`, `kb_eligible_mention_count` and `kb_linked_mention_count`.
- [ ] `document_count` and `sentence_count` count distinct ids, and include documents and sentences that have no annotations.
- [ ] `entity_mention_count` counts distinct annotations mapped to `ALL.Entity` or a descendant. `event_mention_count` counts distinct annotations with type `event`, whether or not they are mapped to the ontology.
- [ ] `topic_sentence_count` counts distinct sentences with at least one topic. A sentence with two topics counts once.
- [ ] `kb_eligible_mention_count` counts entity mentions whose ontology node is KB-eligible (`includeInKb`, including inherited values). `kb_linked_mention_count` counts the eligible mentions that have a KB link, so it is never greater than `kb_eligible_mention_count`.
- [ ] All counts in one response come from the same snapshot generation, even if a new generation is published during the request.
- [ ] With no published snapshot, every count is `0` and the status is `200`. With a snapshot that has no topic or KB files, only the topic or KB counts are `0`.
- [ ] For a snapshot generation without document or sentence files, `document_count` and `sentence_count` fall back to the distinct ids in the annotation files.
- [ ] A request without a valid token returns `401`.
- [ ] The generated frontend client in `frontend/src/lib/clients/core/` includes `analyticsOverview`.

## Out of scope
- Any page or chart (stories 170 and 171).
- Changing the snapshot file schemas.
