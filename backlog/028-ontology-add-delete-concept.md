status: approved
approved_by: David Bracewell
approved_hash: 1a9554b27ec4a493c1d5dbcd96b87c063153bcb3c7f9ade673f5cc9b5b56ecf6

# 028-ontology-add-delete-concept Adding and deleting an ontology concept is saved
Depends on: none

## User story
As a Lang3s user with `ontology:edit`, I want concepts I add or delete in the ontology editor to be saved so that the change is still there after I reload the page.

## Acceptance criteria
- [ ] The backend has routes to create a concept under a parent and to delete a concept, with camelCase `operation_id`s, each checking `Permissions.ontology.edit` and returning 403 without it.
- [ ] Creating a concept with an unknown parent returns 404. Creating one whose name already exists under that parent returns 409. Neither writes anything.
- [ ] Deleting a concept that has children returns 409 and deletes nothing. Deleting an unknown concept returns 404.
- [ ] `add-concept-dialog.svelte` and `delete-concept-button.svelte` call the regenerated API client instead of `features/ontology/stubs.ts`. After a successful add or delete and a page reload, the ontology view shows the change.
- [ ] A failed save shows an error toast, not a success toast.
- [ ] The add and delete stubs are removed from `stubs.ts`.
- [ ] Services tests cover every route outcome above. Frontend tests cover the success and failure paths of both components.

## Out of scope
- Editing a concept's color, properties or mappings (see 029-ontology-update-concept).
- Moving a concept to a different parent.
