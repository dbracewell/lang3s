# E1 Analytics query framework

## Goal
Adding an analytics query should mean writing one Ibis builder, one schema and one route. Today `AnalyticsRepository.annotation_counts` (story 051, hardened by 053) mixes plumbing with query logic: the concurrency slot, the worker thread, the cancellation shield, connection lifecycle, mapping out-of-memory errors to 503, and the "no files yet" check. Every new query would copy all of it.

## Target design
```
services/domain/analytics/
  runner.py      DuckDBRunner.run(fn: Callable[[BaseBackend], T]) -> T
                 slots, to_thread, shield, connect(threads, memory_limit), OOM -> 503, disconnect
  sources.py     annotations(con, root, filters) -> ibis.Table | None
                 resolves the snapshot location, empty check, shared filters
  schemas.py     AnnotationFilter (Pydantic base); each query schema extends it
  queries.py     pure builders: (ibis.Table, params) -> ibis.Table. No I/O, testable with ibis.memtable
  repository.py  one thin method per endpoint, composing the above
```

## Stories
- 055-analytics-query-runner: extract the runner, sources and pure query builders, with no behaviour change.
- 056-analytics-shared-annotation-filters: `AnnotationFilter`, defined once and applied in `sources.annotations`.

## Out of scope
- New endpoints. E3 and E4 add them on top of this framework.
- Caching results, and keeping a connection open across requests.

## Depends on
Nothing. Do this first: E2's switch to snapshot generations, E3 and E4 all build on `sources.py` and `runner.py`.
