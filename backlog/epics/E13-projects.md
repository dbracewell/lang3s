# E13 Projects

## Goal
A user saves a search as a project, picks the documents that matter, and then sees only those documents everywhere in the app while the project is active.

Depends on E12 (206, 207 and 209).

## Current behaviour (why this epic exists)
- Every page covers the whole corpus. No analytics endpoint accepts a document filter.
- `project:create`, `share`, `update` and `delete` already exist as permissions on both sides, but nothing uses them. Every role except `user` has them.

## Target design
- **A project** has a name, a description, an owner, its search criteria (E12) and a list of selected documents.
- **The selected documents are the filter.** The criteria only find candidates. Documents that arrive later never enter a project by themselves; the project shows how many new matches there are, and the user decides.
- **Rejected documents** are remembered, so that they do not come back as new matches. A new match is a document that matches and is neither selected nor rejected. There is no separate time of the last review.
- **Criteria outlive rebuilds:** a KB rebuild deletes all entities and creates them with new ids, and topics can be removed when the topic model is updated. Annotating a document again gives its sentences new ids. Criteria therefore store the topic name, the entity name and type, or the document and text of a sentence, next to the id. A criterion that no longer matches anything is shown as missing and never dropped silently. Document ids survive re-annotation, so the selection stays valid.

### The active project
- The navigation bar shows the active project, with a way to switch or clear it. The choice is kept per user in the browser and survives a reload.
- Every filtered endpoint takes an optional `project_id`. The API looks up the documents itself, so long id lists never travel through the browser, and cached results of different projects never mix.
- An unknown project, or one the user may not see, returns `404`. It never falls back to the whole corpus.
- An active project with no documents shows empty results, not the whole corpus.

| Area | How it is filtered |
| --- | --- |
| Documents, search | Postgres, by joining the project's documents |
| KB explorer and entity profiles | Postgres. Counts are recomputed from the mentions in the project |
| Overview, counts, entities, co-occurrence | DuckDB. The project's documents are joined to each snapshot table once, where the tables are opened, so that no query can miss the filter |

- The stored totals of topics and KB entities cover the whole corpus, so a filtered view must not show them.
- Fixed thresholds, such as more than 10 sentences per term in co-occurrence, can leave a small project with no results. With a project, they are scaled by its share of all sentences, but never below 2 (215).

## Stories (in order)
- 211-project-api: create, list, read, update and delete own projects with their criteria.
- 212-project-documents-api: select, reject and list a project's documents, and list its open matches.
- 213-project-pages: list of projects, "Save as project" from a search, and editing a project.
- 227-project-document-selection: choose documents on the page of a project, including all matches at once.
- 226-project-search-filter-api: `project_id` on the list of documents and on every search.
- 214-active-project: switch the active project, and filter documents and search by it.
- 215-project-analytics-filter-api: `project_id` on every analytics query.
- 217-project-kb-filter: KB explorer and entity profiles follow the active project.
- 216-project-analytics-ui: overview and analytics pages follow the active project.
- 218-project-new-matches: show the number of new matches in the menu and the list of projects.
- 219-project-sharing: share a project with every account, read-only.

Projects are useful from 214 on. After it, 215, 217, 218 and 219 do not depend on each other. 216 needs 215 and 217, because the overview also shows KB entities.

## Decisions (2026-12-31)
- Projects are private until shared, although documents are not. A project shows what someone is working on.
- Sharing means every account can view and activate the project. Only the owner can change it.
- The filter works on whole documents, not on the sentences that matched.
- Building or extending a project always searches the whole corpus, even while another project is active.

## Out of scope
- Sharing with chosen people, or editing together.
- Projects that update themselves.
- A separate topic model or KB per project.
- Limiting who can read a document. A project is a filter, not access control.
