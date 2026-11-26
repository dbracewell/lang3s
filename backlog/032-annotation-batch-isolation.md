status: draft
approved_by:
approved_hash:

# 032-annotation-batch-isolation One bad file doesn't fail its whole annotation batch
Depends on: none

## User story
As a Lang3s data loader, I want a file with a bad or duplicate document ID to fail on its own, and job counts to match what was saved, so that one file doesn't fail 150 and the job's numbers are trustworthy.

## Acceptance criteria
- [ ] The `File.doc_id` request field is limited to the length of the `documents` primary key column (22 characters). A longer ID returns 422 when the job is submitted.
- [ ] A batch where one file's `doc_id` already exists saves every other file and counts only that file as failed. The existing document is left unchanged.
- [ ] Two files in the same batch with the same `doc_id` save the first and count the second as failed.
- [ ] If publishing to Redis fails after documents are committed, those documents count as completed, not failed, and the publish error is logged.
- [ ] Services tests cover each criterion above with the database and Redis mocked.

## Out of scope
- Overwriting or versioning documents that already exist.
- Changing the batch size.
