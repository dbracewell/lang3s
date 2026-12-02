status: approved
approved_by: David Bracewell
approved_hash: ef52f2757e053f7962960495c2431777e9fc75f1b6a0b310fdf07124742e2db1

# 062-reannotate-api Admins, modellers and data loaders can start a reannotation through the API
Depends on: 061-annotation-worker-replace-mode

## User story
As a Lang3s admin, modeller or data loader, I want to start a reannotation of selected documents or of the whole corpus after a model or ontology upgrade, so that stored annotations reflect the current pipeline.

## Acceptance criteria
- [ ] `POST /documents/reannotate` (operation id `documentsReannotate`) accepts either `document_ids` (1 to 10000 unique IDs) or `all: true`, but not both. It also needs a `reason` (`model_upgrade`, `new_model`, `ontology_change` or `other`) and accepts an optional `note` of up to 500 characters. Any other body returns 422 with an `ErrorDetail`.
- [ ] It creates a job of type `reannotation` owned by the caller, with the reason and note stored on the job. It returns 202 with the `Job` and publishes a job update event.
- [ ] The job's batches are built from the stored title and text of each document, so nothing needs to be uploaded again. `all: true` covers every document stored when the request was made.
- [ ] If any requested document ID does not exist, the endpoint returns 404 with an `ErrorDetail` and creates no job.
- [ ] While another `reannotation` job is queued or running, the endpoint returns 409 with an `ErrorDetail`.
- [ ] Only users with the new permission `document:reannotate` may call it. The `admin`, `modeller` and `dataLoader` roles have it, and `user` and `analyst` do not. The permission is added on both the frontend (better-auth) and the backend, and the role-permission parity tests pass. Other users get 403, and requests without a JWT get 401.
- [ ] Tests mock Redis and the queue, and cover the body validation, both selection modes, 404, 409, each role, and 401.

## Out of scope
- The UI (story 063).
- Selecting documents by model version or source.
- Re-uploading files to replace documents.
