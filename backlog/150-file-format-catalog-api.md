status: approved
approved_by: David Bracewell
approved_hash: 8cb27fb8af324ecfe3f3be9665d983977046c0896245f4130689bd305b0d9048

# 150 file format catalog API
Depends on: none

## User story
As a user starting an annotation job from the UI, I want to see every supported input file format with a plain-language description and the parameters it uses, so that I can choose the right format and fill in only the settings that matter for it.

## Acceptance criteria
- [ ] `lang3s.core.io.format` exports a Pydantic model `FileFormatInfo` with the fields `format` (`FileFormat`), `label` (str), `description` (str), `extensions` (list of lowercase extensions, each with a leading dot) and `parameters` (list of `FileParameters` field names the format reads). It also exports a function `file_format_catalog()` that returns one `FileFormatInfo` per `FileFormat` member, in enum declaration order.
- [ ] A unit test fails if a `FileFormat` member is added without a catalog entry, or if any entry has an empty `label` or `description`.
- [ ] `extensions` equals the extensions of the reader that `FileFormat.reader()` builds for that member: `.txt` for TEXT, `.md` and `.markdown` for MARKDOWN, `.html` and `.htm` for HTML, `.csv` and `.tsv` for CSV and TSV, and `.json` and `.jsonl` for JSON, JSON_LINES, FILE and FILE_LINES.
- [ ] `parameters` is `["encoding", "content", "title", "doc_id", "mime_type", "metadata"]` for CSV, TSV, JSON and JSON_LINES, and `["encoding"]` for TEXT, MARKDOWN, HTML, FILE and FILE_LINES.
- [ ] Labels and descriptions match the table below.
- [ ] `GET /job/annotate/formats` (operation_id `jobsListFileFormats`) returns `200` with the result of `file_format_catalog()` serialized as a JSON list.
- [ ] A user without the `job:create` permission gets `403` with an `ErrorDetail` body. A request without a valid token gets `401`.
- [ ] The frontend client is regenerated, so `#lib/clients/core` exports `jobsListFileFormatsOptions`, the `FileFormatInfo` type and `zFileFormat`.

| Format | Label | Description |
| --- | --- | --- |
| TEXT | Plain text | Each .txt file becomes one document. |
| MARKDOWN | Markdown | Each Markdown file becomes one document. |
| HTML | HTML | Each HTML page becomes one document; markup is parsed during annotation. |
| CSV | CSV | Each row of a comma-separated file becomes one document; choose the column that holds the text. |
| TSV | TSV | Each row of a tab-separated file becomes one document; choose the column that holds the text. |
| JSON | JSON | A single object becomes one document, and an array of objects becomes one document per object; choose the key that holds the text. |
| JSON_LINES | JSON Lines | Each line is a JSON object that becomes one document; choose the key that holds the text. |
| FILE | Lang3s file (JSON) | One serialized Lang3s File record, for example exported from another Lang3s instance. |
| FILE_LINES | Lang3s files (JSON Lines) | One serialized Lang3s File record per line. |

## Out of scope
- Any change to how the readers parse files (story 151 covers `doc_id`).
- The upload endpoint and the UI (stories 151 and 152).
- Changes to the CLI script `lang3s.client.annotate`.
