status: approved
approved_by: David Bracewell
approved_hash: 3e3b22bfb37ef244cde0fc801e47ad01fa8a9049a743fc6f22f73f0ff21495ef

# 029-ontology-update-concept Editing a concept's color, properties and mappings is saved
Depends on: 028-ontology-add-delete-concept

## User story
As a Lang3s user with `ontology:edit`, I want changes to a concept's color, properties and mappings in the information panel to be saved so that they are still there after I reload the page.

## Acceptance criteria
- [ ] The backend has a route to update a concept's `color`, `properties` and `mapping`, with a camelCase `operation_id`, checking `Permissions.ontology.edit` and returning 403 without it.
- [ ] Fields left out of the request are unchanged. An unknown concept returns 404. An invalid color or property definition returns 422 and changes nothing.
- [ ] `ontology-editor-information-panel.svelte` calls the regenerated API client instead of `features/ontology/stubs.ts`. After a save and a page reload, the panel shows the saved values.
- [ ] A failed save shows an error toast and leaves the form values in place.
- [ ] `stubs.ts` is deleted and nothing imports it.
- [ ] Services tests cover each route outcome above. Frontend tests cover the success and failure paths of the panel.

## Out of scope
- Renaming or moving concepts.
- Ontology versioning or undo.
