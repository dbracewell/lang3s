status: approved
approved_by: David Bracewell
approved_hash: 1bd5f04b6d270883b26b555d9fc4c8b63ff6d7d4c024a4de10ed60348909a22d

# 101-admin-danger-zone Danger section on the Admin page to delete all documents
Depends on: 100-delete-all-documents-endpoint

## User story
As a Lang3s admin, I want a Danger section on `/admin` with a button that deletes all documents after I confirm, so that I can reset the corpus from the app.

## Acceptance criteria
- [ ] The generated API client is regenerated so it includes `documentsDeleteAll` from story 100. It is not edited by hand.
- [ ] `/admin` shows a Danger section with a destructive "Delete all documents" button only to users with the `document:delete-all` permission. Users without it don't see the section.
- [ ] Clicking the button opens the confirmation dialog, which says that all documents, annotations, topics and analytics data will be deleted and that this cannot be undone. Cancelling sends no request.
- [ ] Confirming calls `documentsDeleteAll` and disables the button while the request runs. On success it shows a toast with the number of documents deleted and invalidates cached queries.
- [ ] A 409 response shows "Can't delete while jobs or an analytics rebuild are running". Any other error shows a generic failure toast and never the server's message.

## Out of scope
- Backend changes (story 100).
- A typed confirmation, or changes to the confirmation dialog component.
- Any other content on the `/admin` page.
