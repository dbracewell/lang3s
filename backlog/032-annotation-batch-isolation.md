status: approved
approved_by: David Bracewell
approved_hash: a42addb296dbdcf0ede5d03f4d1a77abfe689044de9f8fbf2a5de0227b7c7674

# 032-annotation-batch-isolation One bad file doesn't fail its whole annotation batch
Depends on: none

## User story
As a Lang3s data loader, I want a file with a bad or duplicate document ID to fail on its own, and job counts to match what was saved, so that one file doesn't fail 150 and the job's numbers are trustworthy.

## Acceptance criteria
- [ ] The `documents` primary key and every `document_id` column that references it are widened to 255 characters by an Alembic migration that keeps existing rows. `File.doc_id` is limited to 255 characters, and a longer ID returns 422 when the job is submitted.
- [ ] A batch where one file's `doc_id` already exists saves every other file and counts only that file as failed. The existing document is left unchanged.
- [ ] Two files in the same batch with the same `doc_id` save the first and count the second as failed.
- [ ] If publishing to Redis fails after documents are committed, those documents count as completed, not failed, and the publish error is logged.
- [ ] Services tests cover each criterion above with the database and Redis mocked.

## Out of scope
- Overwriting or versioning documents that already exist.
- Changing the batch size.
- Changing the length of generated IDs (`texts.id`, `text_annotations.id`).
