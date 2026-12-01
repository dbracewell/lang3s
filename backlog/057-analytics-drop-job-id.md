status: approved
approved_by: David Bracewell
approved_hash: 8789105216a5abed96647aebd139582d771b498a08e341639fffefe37ef7b568

# 057-analytics-drop-job-id Analytics treats the corpus as one set of documents, not a set of jobs
Depends on: 056-analytics-shared-annotation-filters, 054-analytics-counts-test-page

## User story
As a Lang3s user, I want analytics to count the whole corpus without asking which job produced each annotation, because a corpus annotated in several jobs is one corpus.

## Acceptance criteria
- [ ] `GET /analytics/annotations/counts` no longer accepts `job_id` as a `group_by` value or as a filter. A request that uses either returns 422 with an `ErrorDetail`.
- [ ] Published snapshots are no longer Hive-partitioned by job. A completed job's files move with one directory rename to `annotations/job-42/` (for job 42), and analytics reads `annotations/*/*.parquet` without Hive partitioning. Queries see either none or all of a job's files.
- [ ] Snapshots published before this story, under `annotations/job_id=42/`, are still counted.
- [ ] The regenerated frontend client and the `/analytics/counts` page no longer offer `job_id`, as a checkbox or as a filter. The page's tests are updated to match.
- [ ] Backend tests cover the 422 cases, counts across files from two jobs, and the old and new directory names together.

## Out of scope
- Snapshot generations and rebuilding from Postgres (stories 058 and 059).
- Removing duplicate documents. Document IDs are already unique in Postgres.
