status: approved
approved_by: David Bracewell
approved_hash: 0afe8e3eedaac9ae68b8950f6bbe8ddcce3b766726b5bb0bd75daf42854b8039

# 050-annotation-parquet-snapshots Completed annotation jobs publish their annotations as Parquet files
Depends on: none

## User story
As a Lang3s analyst, I want the annotations from each completed annotation job written to Parquet files, so that the analytics service can query them with DuckDB without loading Postgres or reading partially finished jobs.

## Acceptance criteria
- [ ] A new setting `analytics_data_dir` (environment variable `ANALYTICS_DATA_DIR`, default `data/analytics`) in `lang3s.core.config` sets the root directory for analytics files. It is listed in the repo-root `.env.example`.
- [ ] After the annotation worker saves a batch, it writes one Parquet file with a random UUID name to `_staging/job_id=N/` under `analytics_data_dir` (for job 42: `_staging/job_id=42/3f2a….parquet`). The file has one row per annotation of the saved documents, with columns `annotation_id`, `document_id`, `sentence_id`, `type`, `value`, `mapping`, `content` and `normalized` (strings), plus `metadata_json` (a JSON string). Documents rejected by the save are not written.
- [ ] The worker no longer enqueues annotation payloads or the job-complete message on `analytics_update_queue`. Nothing consumes that queue today.
- [ ] When an annotation job completes, the job's staging directory is moved with one directory rename to `annotations/job_id=N/` under `analytics_data_dir`. Before the move, `annotations/` contains no files for that job.
- [ ] A job that completes with no staged files creates no directory under `annotations/`.
- [ ] If writing a batch's Parquet file or publishing a job's directory raises an error, the error is logged, the batch's documents stay saved in Postgres, and the job still reaches `Completed`. This matches how topic-model failures are handled today.
- [ ] Running `SELECT count(*) FROM read_parquet('annotations/*/*.parquet', hive_partitioning = true)` in DuckDB from `analytics_data_dir` returns the total number of annotations written for all completed jobs, and `job_id` is available as a column.
- [ ] Unit tests use a temporary directory for `analytics_data_dir`, mock Postgres and Redis, and need no models or GPU.

## Out of scope
- An analytics API, DuckDB or Ibis in the services app, or any frontend chart (story 051 and later).
- Deleting a job's Parquet files when the job is deleted, and cleaning up staging directories left by cancelled or failed jobs.
- Removing duplicate annotations when the same document is annotated by more than one job.
- Backfilling Parquet files for jobs that completed before this story.
- Annotation embeddings and event-frame argument columns.
- The `analytics_update_queue_name` setting and the `ANALYTICS_UPDATE` event type. Leave them in place.
