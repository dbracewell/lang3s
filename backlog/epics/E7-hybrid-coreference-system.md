# E7 Hybrid Coreference System (Standard Sieve, Gender Data, Neural Ranker, Hobbs, and Evaluation)

## Goal
Build our own entity-centric implementation of the Stanford Multi-Pass Sieve coreference system (Lee et al., 2011/2013), add a statistical gender/number/animacy data builder (Bergsma & Lin, 2006) and runtime `GenderLexicon`, unify **Stanford Sieve + Neural Ranker (`FastCorefRanker`) + Hobbs (`HobbsCoref`)** into a single precision-ranked `HybridCorefPipeline`, and establish a real-world multi-genre CoNLL benchmark suite to measure coreference quality.

## How All Three Systems Work Together
Instead of running disjoint passes where `_indoc_coref.py` resolves nominals in isolation and Hobbs resolves pronouns afterward without sharing cluster state or feeding back pronoun gender, all three engines operate over a single shared `CorefState` / `MentionCluster` Union-Find store ordered from highest precision to highest recall:

1. **Pass 1 — Speaker & Discourse Identification:** Reuses `_quotes.py` and `_direct_speech.py` (`find_speech_contexts`) to link quoted and unquoted direct-speech first-person pronouns (`I`, `me`, `my`, `mine`, `myself`) to the speaker's cluster, link quoted second-person pronouns (`you`, `your`, `yours`, `yourself`) to the addressee's cluster, leave unaddressed quoted `you` unresolvable, and isolate distinct speakers.
2. **Passes 2–7 — Stanford Deterministic Nominal Sieves:** Exact String Match -> Relaxed Exact String Match -> Precise Constructs (appositives, non-negated predicate nominatives, role appositives, dynamic + dictionary acronyms, demonyms) -> Strict Head Match -> Proper Head Noun Match -> Relaxed Head Match. Merges build high-precision clusters and propagate entity-level attributes (`genders`, `numbers`, `animacies`, `ner_types`, `persons`).
3. **Pass 8 — Neural Semantic Ranker (`FastCorefRanker`):** Scores remaining unlinked nominal/entity clusters to bridge lexically dissimilar aliases (e.g. `"Apple"` <-> `"the tech giant"`, `"the earthquake"` <-> `"the disaster"`), powered by cluster-enriched `gender_idx` and guarded by `CorefState` compatibility invariants (never overrides deterministic sieve links or merges incompatible persons, genders, or animacies). Gracefully skipped when disabled or when `config.models_dir / "coref.pt"` is absent.
4. **Pass 9 — Cluster-Aware Hobbs Pronominal Resolution (`HobbsCoref`):** Runs Hobbs Steps 1–9 + Chomsky Binding Conditions A/B/C + relative-pronoun binding + grammatical role salience against shared `MentionCluster` attributes (enriched by `GenderLexicon`), merges resolved pronouns directly into the winning cluster (so a speaker pronoun `"he"` carries its quoted `"I"` into `"Boris Johnson"`), and propagates gendered pronoun signal back into gender-unknown clusters (`"Dr. Patel"` + `"She"` -> `{"Fem"}`).
5. **Single Finalization Pass:** Picks one canonical mention per cluster (longest proper noun -> longest entity -> earliest mention) and stamps `Metadata.COREF` and `Metadata.COREF_TEXT` onto entity and pronoun token annotations.

## How Gender Data Training Upgrades All Three Systems
`lang3s.training.coref.build_gender_data` builds `[male, female, neutral, plural]` count tables via Bergsma & Lin dependency-path bootstrapping (possessive co-arguments, reflexives, subject-clause pronouns, honorific prefixes) combined with structured seeds (built-in English gendered nouns/titles, optional NLTK `names` and WordNet hypernyms, and optional CSV name-frequency files such as SSA baby names). `GenderLexicon` loads a bundled default `gender_data.json` with an optional runtime override at `config.models_dir / "gender_data.json"`, feeding Sieve cluster attributes, `FastCorefRanker`'s `gender_idx`, and Hobbs' `extract_mention_features`.

## How Quality Is Judged
Pure-Python CoNLL-2012 metrics (MUC, B3, CEAF-e via Hungarian bipartite alignment, and CoNLL F1) plus per-phenomenon breakdown and side-by-side ablation (`hobbs`, `sieve`, `sieve+hobbs`, `hybrid`) run against a curated 15+ document multi-genre real-world benchmark corpus (political news, business/M&A reporting, narrative dialogue, technical/scientific prose, and adversarial precision traps) as well as optional external `.v4_gold_conll` files.

## What Stays Untouched
- `Document` and `TextAnnotation` schemas (`lang3s.nlp.schema`).
- `Metadata.COREF` and `Metadata.COREF_TEXT` downstream contract.
- `coref_pipeline_step` public signature and lazy-import guarantees.
- Existing quote and direct-speech detectors (`_quotes.py`, `_direct_speech.py`).
- Existing `coref.pt` checkpoints keep loading unchanged (story 130 adds a versioned `feature_version: 2` format alongside them).

## Stories
1. `108-gender-data-training-builder` (`Depends on: none`) — Bergsma & Lin dependency bootstrapping + multi-source gender count builder CLI in `lang3s.training.coref`.
2. `121-gender-data-gzip-output` (`Depends on: 108-gender-data-training-builder`) — Builder writes deterministic, compact gzip JSON (`gender_data.json.gz`) atomically.
2a. `109-gender-lexicon-runtime-integration` (`Depends on: 108-gender-data-training-builder, 121-gender-data-gzip-output`) — Runtime `GenderLexicon` with bundled gzip defaults, `models_dir` override, proper-name vs common-noun lookup rules.
2b. `122-gender-lexicon-coref-wiring` (`Depends on: 109-gender-lexicon-runtime-integration`) — Hobbs and neural ranker `gender_idx` wiring.
3. `110-sieve-mention-cluster-core` (`Depends on: 109-gender-lexicon-runtime-integration`) — Mention extractor, `CorefState` / `MentionCluster` Union-Find store, Exact Match, and Relaxed Exact Match sieves.
4. `111-sieve-precise-constructs` (`Depends on: 110-sieve-mention-cluster-core`) — Appositive, predicate nominative, role appositive, acronym, and demonym sieves + `Language.demonyms`.
5. `112-sieve-head-match-passes` (`Depends on: 111-sieve-precise-constructs`) — Strict Head Match, compatible-modifiers guard, Proper Head Noun Match, and Relaxed Head Match sieves.
6. `113-cluster-aware-hobbs-and-speaker-pass` (`Depends on: 112-sieve-head-match-passes`) — Speaker/discourse pass and cluster-aware Hobbs pronominal pass with bidirectional gender propagation.
7. `114-hybrid-coref-orchestrator` (`Depends on: 113-cluster-aware-hobbs-and-speaker-pass`) — `HybridCorefPipeline` combining Sieve + Neural Ranker + Hobbs, missing-checkpoint fallback, stage ablations, and `coref_pipeline_step` wiring.
8. `115-coref-conll-evaluation-metrics` (`Depends on: 114-hybrid-coref-orchestrator`) — Pure-Python MUC, B3, CEAF-e, CoNLL F1, per-phenomenon breakdown, and ablation reporting.
9. `116-real-world-coref-benchmark-suite` (`Depends on: 115-coref-conll-evaluation-metrics`) — Curated multi-genre gold benchmark fixture, CLI evaluator, and deterministic CI quality gates.
10. `129-coref-ranker-hybrid-alignment` (`Depends on: 114-hybrid-coref-orchestrator, 128-coref-training-feature-cache`) — Train `FastCorefRanker` on the examples the hybrid neural pass scores: shared example builder, post-sieve anaphors and candidate clusters, nominal gold mentions, aligned distances, entity vs nominal metrics.
11. `130-coref-ranker-nominal-features` (`Depends on: 129-coref-ranker-hybrid-alignment, 116-real-world-coref-benchmark-suite`) — Determiner and number features, WordNet `nominal_classes.txt`, head-token embedding, per-mention no-antecedent score, and versioned checkpoints, measured against the 129 baseline.
