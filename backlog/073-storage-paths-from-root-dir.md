status: approved
approved_by: David Bracewell
approved_hash: db3cd8434c66b02a058ee1cf21e40f9905aef8925fd888f79e07b7710d752e03

# 073-storage-paths-from-root-dir Analytics storage lives under the root storage directory
Depends on: 072-analytics-counts-mentions-sentences-documents

## User story
As a Lang3s operator, I want every storage location, including analytics files, to be computed from `ROOT_DIR`, so that I configure one directory and the test suite passes again.

## Acceptance criteria
- [ ] `Config.analytics_data_dir` is `root_dir / "analytics"`. Setting `ROOT_DIR` moves it, and with `ROOT_DIR` unset it is `./filestore/analytics` under the working directory. This replaces the `ANALYTICS_DATA_DIR` setting and the `data/analytics` default of story 050 AC1.
- [ ] `ANALYTICS_DATA_DIR` has no effect: setting it does not change `analytics_data_dir`, and the repo-root `.env.example` no longer lists it. The `ROOT_DIR` comment there says analytics files live under `<ROOT_DIR>/analytics`.
- [ ] Every path that `Config` exposes for stored files (`models_dir`, `adapters_dir`, `analytics_data_dir`) is computed from `root_dir`.
- [ ] Tests that pointed analytics at a temporary directory by setting `analytics_data_dir` or `ANALYTICS_DATA_DIR` set `root_dir` or `ROOT_DIR` instead, and still check the same behaviour (rebuild, re-annotation rebuild, snapshots, nuke, repository).
- [ ] `pnpm test` exits 0.

## Out of scope
- Moving or migrating existing analytics files on disk.
- Changing any other setting or storage layout under `root_dir`.
