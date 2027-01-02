status: approved
approved_by: David Bracewell
approved_hash: d057a1042b5f74426a9a686a4a6491192a2065518eaeab871295d4ffd4b33685

# 212-project-documents-api Select and reject the documents of a project
Depends on: 211-project-api

## User story
As an analyst, I want to decide for each document that matches my project whether it belongs to it, so that the project contains only documents I chose.

## Context
Part of E13. The selected documents of a project will be the filter for the rest of the app. The criteria only find candidates.

Each document has one of three states in a project:

| State | Meaning |
| --- | --- |
| selected | part of the project |
| rejected | not part of it, and not offered again |
| undecided | everything else; not stored |

The **open matches** of a project are the undecided documents that match its criteria now. A document that is added later and matches is an open match too, so new matches need no extra bookkeeping. The search for matches always covers the whole corpus and has the limits of 206, such as the closest 200 documents per criterion for a match by meaning.

## Acceptance criteria
- [ ] The owner can set up to 1,000 documents at once to selected, rejected or undecided with `project:update`. They do not have to match the criteria. Setting a document to the state it already has changes nothing.
- [ ] If any of the documents does not exist, the API returns `404` and changes none of them.
- [ ] The API returns a page of the open matches, best first, with their total, matched criteria and sentences as in `POST /search/documents`. Selected and rejected documents are left out before paging, so every page except the last is full.
- [ ] The owner can select or reject all open matches with one request, without sending their ids. Documents that are already selected or rejected keep their state. The response has the number of documents that changed.
- [ ] The API returns a page of the selected or the rejected documents, with their titles and the most recently decided first. A project has the number of its selected and rejected documents.
- [ ] Changing the criteria of a project, annotating documents again and rebuilding the KB keep all selected and rejected documents.
- [ ] Deleting documents removes them from all projects. The projects stay. Deleting a project deletes no documents.
- [ ] A missing criterion is handled as in 206: if it is required, there are no open matches, and the response says which criterion is missing. If the search is unavailable or takes too long, the API returns `503` and changes nothing.
- [ ] A project of another user returns `404`. Without `project:update`, every change returns `403`.

## Out of scope
- All pages (213, 227).
- Filtering other endpoints by project (215, 217, 226).
- Selecting single sentences, and notes or tags on documents.
