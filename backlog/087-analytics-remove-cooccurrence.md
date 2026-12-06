status: approved
approved_by: David Bracewell
approved_hash: 412ce648da55cf3119ef116b6864c4bb2f9301e5d0f35596dc35dcd4f8b871f5

# 087-analytics-remove-cooccurrence Remove co-occurrence from the backend analytics domain
Depends on: 086-analytics-show-item-parts

## User story
As a Lang3s maintainer, I want to remove the co-occurrence endpoint and its backend query, repository and schema code so that the analytics package can be simplified around single-category queries.

## Acceptance criteria
- [ ] `GET /analytics/cooccurrence` is removed from `analytics_router` and requests to it return 404.
- [ ] `CooccurrenceQuery`, `CooccurrenceCell`, `CooccurrenceResponse` and `INT64_MAX` are removed from `analytics/schemas.py`.
- [ ] `queries.cooccurrence_cells` and `AnalyticsRepository.cooccurrence` are removed from `analytics/queries.py` and `analytics/repository.py`.
- [ ] `GET /analytics/counts` and `POST /analytics/rebuild` keep their existing behaviour and tests unchanged.
- [ ] Backend co-occurrence tests (`test_analytics_cooccurrence_two_axis.py` and co-occurrence test cases in other analytics test files) are removed, and `pnpm test`, `pnpm run lint`, and `pnpm run typecheck` pass.

## Out of scope
- Changing `GET /analytics/counts`.
- Removing or editing frontend co-occurrence pages, components, or tests, or regenerating the frontend API client.
