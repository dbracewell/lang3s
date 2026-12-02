status: approved
approved_by: David Bracewell
approved_hash: 56f8fd870b400bf7e3661567a10e61db4117c4f88486ebf33e7ab8e3f576efb6

# 063-reannotate-ui-action Users can reannotate documents from the documents page
Depends on: 062-reannotate-api

## User story
As a Lang3s admin, modeller or data loader, I want a "Reannotate" action on the documents page, so that I can rerun the current pipeline on selected documents or on the whole corpus after a model or ontology upgrade without using the API directly.

## Acceptance criteria
- [ ] On `/documents`, users with `document:reannotate` see a checkbox on each document row and two buttons: "Reannotate selected", enabled only when at least one row is selected, and "Reannotate all". Users without the permission see neither the checkboxes nor the buttons.
- [ ] Either button opens a confirmation dialog. It shows the number of documents (the selection count, or the total for "Reannotate all"), a required reason select (Model upgrade, New model, Ontology change, Other), and an optional note limited to 500 characters by a zod schema in the feature's `schemas.ts`.
- [ ] Confirming calls `documentsReannotate` through the generated TanStack mutation options and the `client` from `#lib/api.ts`, with either the selected IDs or `all: true`. On success, the dialog closes, the selection clears, and a toast says the reannotation job started.
- [ ] A 409 response shows "A reannotation is already running." Any other failure shows a generic error message, never the response body. The dialog stays open in both cases.
- [ ] The code lives in a feature under `src/lib/features/` with `components/`, `schemas.ts` and an `index.ts` barrel. Browser component tests (`*.svelte.test.ts`) mock the API and cover the permission check, both buttons, the dialog validation, success, 409 and other errors. `pnpm run mutate` passes for the changed files.

## Out of scope
- Showing which model version produced each document's annotations.
- Showing reannotation progress anywhere other than the existing job notifications.
- A button for the analytics rebuild on its own.
