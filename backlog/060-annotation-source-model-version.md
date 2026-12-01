status: approved
approved_by: David Bracewell
approved_hash: bbca2b52841b4bf2f598ccf1b3b897f1d99056f6d63a5036d67b263cf382370b

# 060-annotation-source-model-version Annotations record the model version that produced them
Depends on: 057-analytics-drop-job-id

## User story
As a Lang3s modeller, I want every annotation's `source` to name the pipeline component and the model version that produced it, so that I can see which annotations came from an old model and decide what to reannotate after an upgrade.

## Acceptance criteria
- [ ] Every annotation created by the pipeline has a `source` of the form `component@version`, with exactly one `@`.
  - `component` is today's value (`core`, `ner`, `event`, `coref`, or the heavy tagger's source name).
  - `version` is the loaded model's name and version for components backed by a model, for example `core@en_core_web_trf-3.8.0`.
  - For components without a model, `version` is the installed `lang3s-nlp` package version.
- [ ] Code that filters annotations by source (for example `TextAnnotation` purge by `sources`) still matches on the component, so a call with `["ner"]` removes `ner@...` annotations.
- [ ] Annotations already stored keep their old `source` value. No database migration rewrites them.
- [ ] Parquet snapshots gain a string column `source`, and `source` is a new `group_by` option of `GET /analytics/annotations/counts`. Files written before this story, which have no `source` column, are read as `null` for it.
- [ ] Unit tests use fake model metadata, so they download no models and need no GPU. They check the format for each component and the fallback to the package version.

## Out of scope
- Reannotating by version or showing versions in the UI (stories 062 and 063 may use this later).
- Changing how models are loaded or configured.
