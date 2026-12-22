# E8 Annotate files from the UI

## Goal
An authorized user can start an annotation job from the Jobs page. They upload one or more files, choose a file format from a described list, and set the reader parameters in a form. Today this is possible only through the CLI script `lang3s.client.annotate`.

## Current behaviour (why this epic exists)
- `annotate.py` reads files locally with `FileFormat.reader()`, creates an `annotation` job through `POST /job`, sends the records in batches of 100 to `POST /job/annotate`, then sends `complete=True`.
- The API accepts only already-parsed `File` records as JSON. It has no endpoint that accepts raw files, and the services package has no multipart support.
- `FileFormat` has no human-readable description, and nothing says which `FileParameters` fields a format reads.
- `FileParameters.doc_id` is never read by any reader. Every record ID comes from the file path, which is the server's temporary path when the file is uploaded.

## Target design
- **The server parses the files.** Uploads are read by the same Python readers the CLI uses, so the CLI and the UI behave the same way and the reader logic is not written again in TypeScript.
- **The backend is the source of truth for formats.** The format dropdown and the parameter fields that apply to each format come from an API endpoint, not from frontend constants.
- **No new progress mechanism.** The upload endpoint returns the job. The existing `JOB_UPDATE` events update the Jobs table.

## Stories (in order)
- 150-file-format-catalog-api: a description, extensions and applicable parameters for each `FileFormat`, served by `GET /job/annotate/formats`.
- 151-annotate-upload-api: `POST /job/annotate/upload` (multipart) creates, fills and completes an annotation job from uploaded files. The readers start honouring `FileParameters.doc_id`.
- 152-annotate-upload-ui: an Annotate button and dialog on the Jobs page, with a described format dropdown and a parameters form.

## Decisions (2026-12-21)
- Option B (server-side parsing) was chosen over parsing in the browser.
- A new dependency, `python-multipart`, is accepted for `lang3s-services`.

## Out of scope
- Background or resumable parsing of very large uploads. Parsing runs inside the request, within a configured size limit.
- Importing a parameters JSON file in the UI.
