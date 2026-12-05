status: approved
approved_by: David Bracewell
approved_hash: 563169fd03b722679b3ea365ff26dcf3a6a16e2d19c3fd9ff4f1e44a703c0371

# 081-analytics-remove-annotation-endpoints The old annotation counts and co-occurrence endpoints are removed
Depends on: 080-analytics-cooccurrence-page-two-axis

## User story
As a Lang3s maintainer, I want the replaced `/analytics/annotations/*` endpoints and their query code removed, so that there is one way to count and pair analytics items.

## Acceptance criteria
- [ ] `GET /analytics/annotations/counts` and `GET /analytics/annotations/cooccurrence` are removed, and requests to them return 404.
- [ ] `AnnotationCountsQuery`, `AnnotationCountsResponse`, `AnnotationCooccurrenceQuery`, `AnnotationCooccurrenceRow`, `AnnotationCooccurrenceResponse`, `AnnotationGroupBy`, `AnnotationCooccurrenceBy`, and the `queries.py` builders and repository methods used only by those endpoints, are removed together with their tests. Code still used by `GET /analytics/counts` or `GET /analytics/cooccurrence` stays.
- [ ] The frontend client is regenerated, and no frontend code refers to `analyticsAnnotationCounts` or `analyticsAnnotationCooccurrence`.
- [ ] The tests for `GET /analytics/counts`, `GET /analytics/cooccurrence` and the analytics pages pass unchanged, and all quality gates pass.

## Out of scope
- Any change to the behaviour of the new endpoints or pages.
- Changes to the snapshot format.
