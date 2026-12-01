status: approved
approved_by: David Bracewell
approved_hash: cf8ddcdd6d72665bf2190acbe62a568875f87e7a278df61d7b7087e814de7468

# 059-analytics-rebuild-from-postgres Admins can rebuild the analytics snapshot from Postgres
Depends on: 058-analytics-snapshot-generations

## User story
As a Lang3s admin, I want to rebuild the analytics snapshot from the annotations stored in Postgres, so that analytics matches the database after a reannotation, and so that documents annotated before Parquet snapshots existed are included.

## Acceptance criteria
- [ ] `POST /analytics/rebuild` (operation id `analyticsRebuild`) creates a job of type `analyticsupdate`, returns 202 with that `Job`, and runs the rebuild in the background. Job progress events are published like those of other jobs.
- [ ] The rebuild streams every annotation in Postgres, in batches of at most `analytics_rebuild_batch_size` documents (a new setting, default 500), into a new generation `gen-N+1`, with the same columns as the published snapshots. It then replaces `CURRENT` to point at the new generation. Queries that started before the switch finish on the old generation.
- [ ] After a rebuild, counts match a count of the same annotations taken directly from Postgres. A test checks this on a fixture database that has documents saved both before and after story 050.
- [ ] A document whose annotation job is still running, so that its batch file is in `_staging/`, is not in the rebuilt generation. After that job publishes, the document is counted exactly once.
- [ ] Rebuilds and job publishes hold the same Redis lock. A second rebuild request while one is running returns 409 with an `ErrorDetail`.
- [ ] After a successful switch, generations older than the previous one are deleted. If the rebuild fails, the partly written generation is deleted, `CURRENT` is unchanged, and the job ends `Failed`.
- [ ] Only users with the new permission `analytics:rebuild` may start a rebuild, and only the `admin` role has it. The permission is added on both the frontend (better-auth) and the backend, and the role-permission parity tests pass. Other users get 403, and requests without a JWT get 401.
- [ ] Tests mock Redis, use a temporary `analytics_data_dir`, and cover the lock, failure clean-up and permissions.

## Out of scope
- A frontend button for the rebuild (the endpoint can be called from the API docs or by the reannotation flow).
- Rewriting only the affected parts of a generation.
- Scheduled rebuilds.
