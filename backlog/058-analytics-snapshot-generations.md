status: approved
approved_by: David Bracewell
approved_hash: fbf005cb19467a922b526a47421da968f9d3200d4af6b4953eb9f90fa5bc788e

# 058-analytics-snapshot-generations Analytics reads one snapshot generation that can be swapped atomically
Depends on: 057-analytics-drop-job-id

## User story
As a Lang3s user, I want analytics to read from a complete snapshot generation that can be replaced in one step, so that a later rebuild never shows me an empty or half-built corpus.

## Acceptance criteria
- [ ] `analytics_data_dir/CURRENT` holds the name of the current generation, for example `gen-0003`. Analytics reads `CURRENT` once per query and reads only `gen-0003/annotations/*/*.parquet`.
- [ ] `CURRENT` is only ever replaced with `os.replace` of a fully written temporary file. A test that reads it while another thread replaces it repeatedly never sees a partial or empty name.
- [ ] Publishing a completed job moves its staged directory into the current generation's `annotations/` with one directory rename, as before. Staging stays at `analytics_data_dir/_staging/`.
- [ ] When `CURRENT` is missing and an `annotations/` directory exists at the root (the layout from stories 050 and 057), the next publish moves it to `gen-0001/annotations/` and then writes `CURRENT`. Queries before and after that move return the same counts.
- [ ] When `CURRENT` is missing and nothing has been published, the counts endpoint returns `{"rows": []}`.
- [ ] A `CURRENT` that names a missing directory, or that contains anything other than `gen-` followed by four or more digits, is logged as an error and treated as an empty corpus. A path in `CURRENT` can never point outside `analytics_data_dir`.
- [ ] Tests cover the read path, the publish path, the migration, the empty case, and the invalid `CURRENT` cases.

## Out of scope
- Building a new generation from Postgres, and deleting old generations (story 059).
- Any API or frontend change.
