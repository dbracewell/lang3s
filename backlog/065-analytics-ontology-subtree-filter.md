status: approved
approved_by: David Bracewell
approved_hash: 81a84a12685613be3764cba08eaa37d8ee1ba479294241cc9970437b692bbf94

# 065-analytics-ontology-subtree-filter Users can filter analytics to an ontology subtree
Depends on: 064-analytics-counts-by-ontology-node

## User story
As a Lang3s analyst, I want to restrict analytics to annotations under one ontology node, so that, for example, "Entity.Person" includes every kind of person in the ontology.

## Acceptance criteria
- [ ] `AnnotationFilter` gains an optional `node` filter holding an ontology path, for example `ALL.Entity.Person`. It matches annotations mapped to that node or to any of its descendants, so it applies to every analytics endpoint that uses `AnnotationFilter`.
- [ ] `node` must be one or more labels separated by `.`, where each label contains only letters, digits and `_`, and it is at most 255 characters long. Any other value returns 422 with an `ErrorDetail`.
- [ ] A valid path that names no ontology node returns 404 with an `ErrorDetail`.
- [ ] `ALL.Entity.Person` does not match a sibling whose name starts the same way, such as `ALL.Entity.PersonGroup`.
- [ ] Tests cover the node itself, its descendants, the sibling case, unmapped annotations (never matched), 422, 404, and `node` combined with `type`.

## Out of scope
- Rolling up to a depth (story 066).
- Filters on several nodes at once.
