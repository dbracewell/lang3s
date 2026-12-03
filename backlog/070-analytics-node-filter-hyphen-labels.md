status: approved
approved_by: David Bracewell
approved_hash: 5ffaf1c7792a765d8dbffe640ba17add24375aa708552c564964883c84fb52a2

# 070-analytics-node-filter-hyphen-labels Users can filter analytics to ontology nodes whose names contain hyphens
Depends on: 065-analytics-ontology-subtree-filter

## User story
As a Lang3s analyst, I want to filter analytics to any ontology node I can create, including one named with a hyphen such as `ALL.Entity.Pre-Med`, so that every node in my ontology can be used as a filter.

## Acceptance criteria
- [ ] The `node` filter of `AnnotationFilter` accepts labels made of letters, digits, `_` and `-`, the same characters that `OntologyConceptCreate.name` and the ontology seeder allow. It is still at most 255 characters long.
- [ ] `node=ALL.Entity.Pre-Med` returns annotations mapped to `ALL.Entity.Pre-Med` or to any of its descendants, and a valid path that names no node still returns 404 with an `ErrorDetail`.
- [ ] Empty labels (`ALL..Entity`, a leading or trailing `.`) and any other character (for example a space, `*`, `|`, `;`, a quote or a non-ASCII letter) still return 422 with an `ErrorDetail`.
- [ ] `ALL.Entity.Pre` does not match its sibling `ALL.Entity.Pre-Med`, and `ALL.Entity.Pre-Med` does not match `ALL.Entity.Pre`.
- [ ] Tests cover a hyphenated node and its descendants, the hyphen sibling case, and the 422 and 404 cases.

## Out of scope
- Changing which characters ontology concept names allow.
- Filters on several nodes at once.
