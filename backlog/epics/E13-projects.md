# E13 Projects

## Goal
A user saves a search as a project, picks the documents that matter, and then sees only those documents everywhere in the app while the project is active.

Depends on E12 (206, 207 and 209).

## Current behaviour (why this epic exists)
- Every page covers the whole corpus. No analytics endpoint accepts a document filter.
- `project:create`, `share`, `update` and `delete` already exist as permissions on both sides, but nothing uses them. The `admin`, `analyst` and `modeller` roles have them. `user` and `dataLoader` do not.

## Target design
- **A project** has a name, a description, an owner, its search criteria (E12) and a list of selected documents.
- **The selected documents are the filter.** The criteria only find candidates. Documents that arrive later never enter a project by themselves; the project shows how many new matches there are, and the user decides.
- **Rejected documents** are remembered, so that they do not come back as new matches.
- **Criteria outlive rebuilds:** a KB rebuild deletes all entities and creates them with new ids, and topics can be removed when the topic model is updated. Criteria therefore store the topic name, or the entity name and type, next to the id. A criterion that no longer matches anything is shown as missing and never dropped silently. Document ids survive re-annotation, so the selection stays valid.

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
- Fixed thresholds, such as more than 10 sentences per term in co-occurrence, can leave a small project with no results. 215 decides how they scale.

## Stories (in order)
- 211-project-api: create, list, read, update and delete own projects with their criteria.
- 212-project-documents-api: select, reject and list a project's documents.
- 213-project-pages: list of projects, "Save as project" from a search, and choosing documents, including all results at once.
- 214-active-project: switch the active project, and filter documents and search by it.
- 215-project-analytics-filter-api: `project_id` on every analytics query.
- 216-project-analytics-ui: overview and analytics pages follow the active project.
- 217-project-kb-filter: KB explorer and entity profiles follow the active project.
- 218-project-new-matches: show and review new matches since the last review.
- 219-project-sharing: share a project with every account, read-only.

After 214, the stories 215, 217, 218 and 219 do not depend on each other. Projects are useful from 214 on.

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
