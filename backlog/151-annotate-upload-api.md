status: approved
approved_by: David Bracewell
approved_hash: 9a3323a5dfc715a3c66c4855f37f0f092f7d4a9a33a463e5af81c40ed8928185

# 151 annotate uploaded files API
Depends on: 150-file-format-catalog-api

## User story
As a user with the `job:create` permission, I want to upload raw files with a file format and reader parameters and get back an annotation job, so that I can annotate documents without running the CLI script.

## Acceptance criteria
- [ ] `POST /job/annotate/upload` (operation_id `jobsAnnotateUpload`) accepts `multipart/form-data` with these fields: `files` (one or more files), `file_format` (a `FileFormat` value), an optional `parameters` (a JSON string validated as `FileParameters`) and an optional `name` (1 to 255 characters; the default is `Annotation ` followed by the current ISO timestamp, as in `JobService.annotate`). It reads every file with `FileFormat.reader()`, creates one `annotation` job owned by the caller, queues every record in batches that meet the `JobAnnotateRequest` limits, marks the job complete as `complete=True` does, and returns `201` with a `Job` whose `total` equals the number of records read.
- [ ] Every queued `File` has its `path` and `doc_id` built from the uploaded file's base name (with any client directory part removed) and the reader's usual per-record index suffix. No queued record contains the server's temporary directory path. Temporary files are deleted when the request ends, whether it succeeds or fails.
- [ ] When `parameters.doc_id` is set, the CSV, TSV, JSON and JSON Lines readers take each record's `doc_id` from that column or key. A missing or empty value falls back to the path-based ID. A unit test covers each structured reader.
- [ ] An invalid `parameters` JSON, an empty `files` list, two uploaded files with the same base name, or a file the reader rejects (wrong extension, malformed CSV or JSON, or a decoding error) returns `400` with an `ErrorDetail` that names the file but includes no file content. No job is created and nothing is queued.
- [ ] An upload whose total size exceeds the new `Config` setting `annotate_upload_max_bytes` (default 100 MiB) returns `413` with an `ErrorDetail` from a new coded `PayloadTooLargeException`. No job is created.
- [ ] If another `annotation` job is already running, the endpoint returns `429` (`TooManyRequestsException`) before it creates a job, so no orphan `waiting` job is left behind.
- [ ] A user without the `job:create` permission gets `403` and no job is created. A request without a valid token gets `401`.
- [ ] The job's `JOB_UPDATE` event is published as it is for `POST /job/annotate`.
- [ ] The frontend client is regenerated, so `#lib/clients/core` exports `jobsAnnotateUploadMutation`.

## Notes
- Add `python-multipart` to `lang3s-services` with `pnpm uv add --package lang3s-services python-multipart`. `pnpm run check-deps` must still pass.
- Reuse `JobRepository.create` and `JobRepository.annotate`. Don't create a second queueing path.

## Out of scope
- Background or asynchronous parsing. Parsing happens inside the request.
- Archive uploads (zip, tar).
- The UI (story 152) and changes to the CLI script.
