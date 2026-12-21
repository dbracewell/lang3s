status: approved
approved_by: David Bracewell
approved_hash: aabc0b394e58288eb739c5f9281ee763aff0f9993c45f74d087f3e020cf1720d

# 152 annotate files from the Jobs page
Depends on: 150-file-format-catalog-api, 151-annotate-upload-api

## User story
As a user with the `job:create` permission, I want an Annotate button on the Jobs page that lets me upload files, choose a described file format and define the reader parameters, so that I can start an annotation job without the CLI.

## Acceptance criteria
- [ ] The Jobs page header (`/system/jobs`) shows an "Annotate" button only when the current user has the `job:create` permission.
- [ ] Clicking the button opens an `AnnotateDialog` (in `features/jobs/components/`) with these controls: a multi-file picker, an optional job name, a file format dropdown and a parameters section.
- [ ] The format dropdown lists every entry returned by `jobsListFileFormatsOptions` (from `#lib/clients/core/@tanstack/svelte-query.gen.ts`). Each option shows the format's `label` and its `description`, and the selected format's description stays visible below the dropdown. The file picker's `accept` attribute is set to the selected format's `extensions`.
- [ ] The parameters section shows only the fields named in the selected format's `parameters`: encoding (default `utf-8`), content column or key (default `content`), title column or key, document ID column or key, MIME type (default `text/plain`), and metadata columns or keys (a list where items can be added and removed). Changing the format hides fields that no longer apply and leaves them out of the request.
- [ ] A zod schema in `features/jobs/schemas.ts` validates the form. Submit is disabled until a format and at least one file are chosen. Encoding and, when shown, the content column must not be empty. Name is at most 255 characters. Empty optional fields are left out of the `parameters` JSON. Invalid input shows an inline error and sends no request.
- [ ] Submitting sends one multipart request to `POST /job/annotate/upload` through the generated client (`jobsAnnotateUpload`), with the selected files as browser `File` objects. While it is pending, the submit button is disabled and shows a spinner, so a second click sends no second request.
- [ ] On `201` the dialog closes, a success toast names the job, and the job list query is invalidated so the new job appears in the table.
- [ ] On `400`, `413` or `429` the dialog stays open with the user's input kept, and it shows a status-specific message: the file could not be read (with the server's `ErrorDetail` message as plain text), the upload is too large, or another annotation job is already running. No other error text is shown.
- [ ] If loading the formats fails, the dialog shows an error message and submit stays disabled.

## Notes
- The generated `zBodyJobsAnnotateUpload` types `files` as `z.array(z.string())`, so the SDK's request validator rejects browser `File` objects. Call the generated client for this request without the request validator (for example through `client.post` from `#lib/api.ts`, or by passing `requestValidator: undefined`), and never hand-edit `src/lib/clients/core/`.

## Out of scope
- Importing or exporting a parameters JSON file.
- Previewing the parsed records before upload.
- Showing upload progress per file. Job progress continues to come from the Jobs table.
- Backend changes (stories 150 and 151).
