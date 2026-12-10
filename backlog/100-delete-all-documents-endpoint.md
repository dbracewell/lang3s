status: approved
approved_by: David Bracewell
approved_hash: 5a7535fd3ee72c5c50e98ec1ca56f873124de76ec92ec07931029c863b7a9499

# 100-delete-all-documents-endpoint Admin-only endpoint that deletes all documents
Depends on: none

## User story
As a Lang3s admin, I want an API endpoint that deletes every document with its annotations, topics and analytics data, and that only admins can call, so that the corpus can be reset without touching the database or files by hand.

## Acceptance criteria
- [ ] A new `document:delete-all` permission is granted to the `admin` role only, on both the frontend (`permissions.ts`) and the backend (`Permissions.document.delete_all`). Other roles keep their current permissions.
- [ ] `DELETE /documents` (operation id `documentsDeleteAll`) removes every row from `documents`, `texts`, `text_annotations`, `topics` and `sentence_topics`, and every file and generation under `analytics_data_dir`, then returns 200 with the number of documents deleted. Jobs, metadata, ontology and users are left unchanged.
- [ ] Without `document:delete-all` the endpoint returns 403, and without a valid token 401, and nothing is deleted.
- [ ] While a job is pending or running, or the analytics snapshot lock is held, the endpoint returns 409 with a `ConflictException` and nothing is deleted. It holds the analytics lock while it deletes, so no rebuild or publish starts during the delete.
- [ ] If deleting the database rows fails, the transaction is rolled back, no analytics files are removed, and the client gets a generic error.

## Out of scope
- Any user interface (story 101).
- Deleting single documents, or deleting by filter.
- Jobs, metadata definitions, ontology, users, and better-auth data.
- Undo, backups, or soft delete.
