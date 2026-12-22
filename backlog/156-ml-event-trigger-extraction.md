status: approved
approved_by: David Bracewell
approved_hash: 16cfac33ecdc0fdc723394cce50e00157b4e7cba67ea21a75f2c81dd42248436

# 156 ml event trigger extraction and improved context arguments
Depends on: none

## User story
As a user exploring extracted events in Lang3s, I want event extraction to use the HeavyTagger `event_trigger` adapter mapped directly to a cleaned `verb_ontology.json` alongside improved light-verb agent recovery and `time`/`location` attachment so that polysemous verbs are disambiguated in context (instead of static lexicon collisions like `have` -> `GIVING_BIRTH`) and event context arguments are reliably captured.

## Acceptance criteria
- [ ] `backend/packages/nlp/src/lang3s/nlp/ontology/verb_ontology.json` is regenerated from the validated `build_verb_ontology.py` hierarchy (no concrete-noun/non-verbal frames, no duplicate FrameNet mappings, and each leaf includes its own `event:LeafName` mapping) so `get_ontology().get_ontology_concept_for_mapping("event:" + leaf)` resolves every leaf directly.
- [ ] When a document contains `event_trigger` annotations (from `HeavyTagger`), `EventExtractor.extract_events` uses those spans as triggers (resolving arguments from `trigger.head` and setting `Event.type_` to `trigger.value`) instead of looking up lemmas in `event_lexicon.json`; when no `event_trigger` annotations are present, it falls back to `event_lexicon.json`.
- [ ] For nominal triggers governed by a light verb as direct object (for example `The CEO made a bold decision to resign`), `EventExtractor` recovers the light verb's subject (`CEO`) as `agent` when the nominal trigger has no direct agent, and recovers the governing subject for infinitival `xcomp`/`acl` triggers (`resign`).
- [ ] `EventExtractor.get_context_arguments` attaches `Temporal_And_Occurrence` (`time`) and `Spatial_Geographic` or `Facility` (`location`) entities across prioritized anchors: direct trigger modifiers, governing light-verb modifiers, patient-head modifiers, and nested prepositional phrases (for example `in Cairo` in `assassinated ... during a military parade in Cairo` and `in New York` / `on Monday` in `launched an investigation ... in New York on Monday`).
- [ ] `EventExtractor.get_clean_np_span` ignores synthetic `event@...` `MISC` entities so previously attached event spans do not leak into another event's `agent`, `patient`, or `complement`.
- [ ] Unit tests in `backend/packages/nlp/tests/` cover ontology leaf resolution, `event_trigger`-driven extraction, `event_lexicon.json` fallback, light-verb/infinitival agent recovery, multi-anchor `time`/`location` attachment (including `Facility`), and synthetic `MISC` span filtering without loading model weights.

## Out of scope
- Replacing dependency-based argument extraction with a neural SRL model.
- Committing trained adapter weight files (`event_trigger_head.pt`) to the repository.
- Changes to `services/` API schemas, database tables, or `frontend/` UI components.
- Removing `event_lexicon.json` (kept as a fallback when no `event_trigger` adapter is installed).
