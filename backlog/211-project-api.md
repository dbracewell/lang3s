status: approved
approved_by: David Bracewell
approved_hash: 7885d65b7b06004ecdef6cc4bcc82996aa8c7721fa024ff45f7c2734ecf1ae31

# 211-project-api Save a search as a project
Depends on: 206-document-search-api

## User story
As an analyst, I want to save the criteria of a search as a project, so that I can return to a question and build a set of documents for it.

## Context
First story of E13. The permissions `project:create`, `project:update` and `project:delete` exist on both sides, but nothing uses them. This story adds the tables and the API for projects. Selecting documents follows in 212.

A project has a name, a description, an owner and 1 to 20 criteria, in the format of `POST /search/documents`.

Most ids in criteria do not last. A KB rebuild gives entities new ids, and annotating a document again gives its sentences new ids. Document ids do last. The API therefore stores more than the id, and uses it to find the example again:

| Criterion | Stored with the id | Found again by |
| --- | --- | --- |
| KB entity | name and type | the same name and type; if several match, the most mentioned one |
| Similar sentence | document and text | the same text in the same document |
| Similar document | title | not needed |
| Topic | nothing, its name is the id | not needed |

The stored values are only used if the id no longer exists.

## Acceptance criteria
- [ ] A user with `project:create` can create a project with a name (1 to 100 characters, not only whitespace), a description (up to 2,000 characters, may be empty) and 1 to 20 criteria. The owner is always the user who sends the request.
- [ ] Users can list and read their own projects. The list is paged, with the most recently changed first.
- [ ] The owner can change the name, the description and the criteria with `project:update`, and delete the project with `project:delete`. Without the permission for an action, the API returns `403`.
- [ ] A project of another user returns `404` for every action, the same as one that does not exist, and is never in the list.
- [ ] A project returns its criteria in the order in which they were saved, including `required` and `mode`. Each has its current id, its name, title or text, and whether it is missing. A sentence also has the id of its document.
- [ ] After a KB rebuild or after annotating documents again, a criterion refers to the same entity or sentence if it can be found as described above. If not, it is marked as missing and stays in the project.
- [ ] Saving a criterion whose entity, topic, document or sentence does not exist returns `422` with its position, as does a syntax error in a text. A missing criterion that is already in the project can be saved again without changes.
- [ ] Creating the tables does not change existing data, and the migration can be reverted.

## Out of scope
- Selecting documents (212) and all pages (213).
- Sharing projects (219).
- Moving a project to another owner, or cleaning up the projects of deleted accounts.
- Any change to `POST /search/documents`.
