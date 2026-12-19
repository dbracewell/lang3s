status: approved
approved_by: David Bracewell
approved_hash: 5694e697da7599547b605ce050c4afa4f22c6cfe686c13fa951db06c407716aa

# 139-coref-benchmark-production-pipeline Run the coref benchmark CLI on the same annotations production uses
Depends on: none

## User story
As an NLP developer, I want `coref-eval` to annotate benchmark documents with the same steps that run before coref in production (embedding, heavy tagger, NER), so that its scores describe what users get and the neural stage is measured on the features it was trained on. Today it parses with spaCy only, so no mention has an NER type, organizations such as "Apple" pick up a feminine gender from the name lexicon, and the neural stage makes no merges.

## Acceptance criteria
- [ ] The steps that run before coref are defined once in `lang3s.nlp`. The production pipeline in `lang3s.nlp.main`, the ranker trainer's default pipeline in `lang3s.training.coref.train_coref_ranker`, and `coref-eval` all use that one definition.
- [ ] By default, `coref-eval` runs those steps on every loaded benchmark document before it runs the profiles. The first line of its report names the annotation mode (`production` or `parse-only`).
- [ ] `coref-eval --parse-only` keeps today's spaCy-only behavior and prints the same tables it prints today.
- [ ] The extra steps change no token boundaries, so every gold mention stays aligned to the same token span. A CLI test with fake steps (no model downloads) shows that the steps run once per document before any profile, and that the gold spans are unchanged.
- [ ] The pytest benchmark gate from story 116 still parses with spaCy only, needs no models, and its thresholds are unchanged.

## Out of scope
- Changing the pytest gate's thresholds or fixture.
- Running the event or keyphrase steps, which run after coref.
- Any change to coreference behavior.
