# E2 Reannotation

## Goal
After a model upgrade, a new model, or a pipeline or ontology change that alters extraction, an authorized user can choose "Reannotate" in the UI for selected documents or for the whole corpus. The stored documents are run through the current pipeline again. Their old annotations are replaced in Postgres, and analytics shows only the new annotations, with no window in which queries see an empty or half-built corpus.

## Current behaviour (why this epic exists)
- `save_docs_to_db` (`services/apps/annotation.py`) rejects any document whose ID already exists and only logs a warning. There is no way to reannotate.
- Because a document ID is stored once, the analytics corpus is already the union of all jobs. `job_id` is only the unit in which Parquet files are published, not something users care about.
- Parquet files are append-only. Deleted documents and documents from before story 050 are never reflected.

## Target design
- **Postgres is the source of truth.** A reannotation replaces a document's annotation rows (and whatever is derived from them, such as sentences and embeddings) in one transaction per document.
- **Snapshot generations.** Analytics reads `analytics_data_dir/CURRENT`, which names a generation directory (`gen-0007/annotations/part-*.parquet`).
  - A normal annotation job appends its files to the current generation, as happens today.
  - A rebuild exports every annotation from Postgres into `gen-N+1/`, switches `CURRENT` with `os.replace`, and deletes old generations after a grace period.
  - Publishes and rebuilds take the same lock.
- **A rebuild runs** when a reannotation job completes, when documents are deleted, and from an admin "Rebuild analytics" action. That action also backfills documents from before story 050.

## Stories (in order)
- 057-analytics-drop-job-id: one corpus, no `job_id` in the API; a job's files go under `annotations/job-N/` with no Hive partitioning.
- 058-analytics-snapshot-generations: a `CURRENT` pointer and `gen-NNNN/` directories; existing files are migrated.
- 059-analytics-rebuild-from-postgres: an `analyticsupdate` job, a Redis lock, clean-up of old generations, an admin-only `analytics:rebuild` permission.
- 060-annotation-source-model-version: `source` becomes `component@version`, and is added to snapshots and to `group_by`.
- 061-annotation-worker-replace-mode: a `reannotation` job type replaces annotations, sentences and embeddings per document, with no topic changes, and triggers a rebuild.
- 062-reannotate-api: `POST /documents/reannotate` with a reason and note, and a `document:reannotate` permission.
- 063-reannotate-ui-action: checkboxes, "Reannotate selected" and "Reannotate all", and a confirmation dialog on `/documents`.

**Order matters.** 058 and 059 must merge before 061. Otherwise a reannotated document's old annotations stay in the append-only snapshot and are counted twice.

## Decisions (2026-12-01)
- **Who may reannotate:** the `admin`, `modeller` and `dataLoader` roles, through a new `document:reannotate` permission. The analytics rebuild alone is admin-only.
- **What reannotation changes:** everything the pipeline produces (annotations, sentences, embeddings). Topic models are not refit and topic assignments are left unchanged.
- **Pipeline versioning:** the existing annotation `source` field records `component@version` (story 060). Selecting documents by version comes later.

## Notes
- **Ontology mapping changes don't need reannotation** once E3 joins mappings at query time. Only changes that alter what the pipeline extracts (models, ontology-driven taggers) do.
- **A full rebuild costs time in proportion to the corpus.** That's fine up to low millions of annotations. Rewriting only the affected parts of the snapshot is a later optimization, not part of this epic.

## Out of scope
- Re-uploading files to replace documents (re-upload with "replace existing"). It can reuse replace mode (061) later.
- Undoing a reannotation, and keeping a history of earlier annotation versions.
- Scheduled or automatic reannotation when a model is deployed.

## Depends on
E1 story 1, since `sources.py` is where `CURRENT` is resolved.
