status: approved
approved_by: David Bracewell
approved_hash: ec310e891ca4ee0f49aea221ed2154fe9f485d91a2f77744f9001570797a1ed0

# 157 event argument extraction fixes for control verbs, clauses, possessives, and time
Depends on: 156-ml-event-trigger-extraction

## User story
As a user reading extracted events on real news documents, I want dependency argument extraction to handle object-control infinitives, coordinated verbs, relative clauses, possessive noun phrases, true clausal complements, and nested temporal phrases so that extracted agents, patients, complements, and times match the actual sentence semantics.

## Acceptance criteria
- [ ] For an `xcomp` verb trigger without a direct agent whose governing verb has a direct object (`dobj`/`obj`, for example `the Queen invited Mr Wilson to form a new minority government` or `Mike asked me to carry on`), `EventExtractor` assigns the governing verb's direct object (`Mr Wilson`, `me`) as `agent` rather than its subject; subject-control verbs without a direct object continue to inherit the governing `nsubj`.
- [ ] `CLAUSAL_COMP_DEPS` excludes `advcl` and `relcl` so adverbial clauses (`Simply put`, `Although Mr Raskin drove...`, `since it first appeared...`) and relative clauses (`which sees him team up`) are not extracted as `complement`, while `ccomp`, `xcomp`, `oprd`, and `acl` complements remain extracted.
- [ ] In `EventExtractor.get_clean_np_span`, an `NP` phrase chunk or noun chunk starting with a possessive clitic (`'s` or `’s`, for example `'s fourth biggest bank` or `'s policies`) is skipped in favor of the dependency subtree that includes the possessor (`the world's fourth biggest bank`, `BNP's policies`).
- [ ] For a coordinated verb trigger (`dep == "conj"`) without a direct agent (for example `The pop star said ... and called his own genre dead`), `EventExtractor` inherits the governing verb's `nsubj` (`pop star`); for a relative-clause verb trigger (`dep == "relcl"`) whose subject is a relative pronoun (`that`, `which`, `who`, `whom`), `EventExtractor` resolves `agent` to the modified noun (`the team` in `the team that created the Macintosh`).
- [ ] In `EventExtractor.get_context_arguments`, a nested prepositional phrase whose inner preposition is `of` and whose outer preposition is in `TIME_PREPS` (for example `at the end of 2004`, `before the end of February`) attaches the `Temporal_And_Occurrence` entity as `time`, and duration/temporal `pobj` entities are not duplicated into `complement`.
- [ ] Unit tests in `backend/packages/nlp/tests/` cover all five fixes without loading model weights.

## Out of scope
- Retraining or modifying the HeavyTagger `event_trigger` adapter.
- Changes to `verb_ontology.json`, `services/`, or `frontend/`.
- Neural/ML semantic role labeling (SRL) models.
