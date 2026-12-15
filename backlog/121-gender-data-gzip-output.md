status: approved
approved_by: David Bracewell
approved_hash: 70e9dcd37d7d17abc8717822a94dea444ffe30d2aee16f211e6964e7fad50695

# 121-gender-data-gzip-output Write gender data as compact gzip JSON
Depends on: 108-gender-data-training-builder

## User story
As an NLP developer, I want `build_gender_data` to write gzip-compressed JSON, so that the gender data bundled in `lang3s.nlp` is about 0.6 MB instead of 6.5 MB.

## Acceptance criteria
- [ ] When `--output` ends in `.gz`, `build_gender_data` writes gzip-compressed, compact JSON (`separators=(",", ":")`, `sort_keys=True`, UTF-8), and `json.loads(gzip.decompress(...))` returns the same payload as a plain `.json` build from the same inputs.
- [ ] The gzip header has `mtime=0` and no embedded file name, so two builds from the same inputs write byte-identical `.gz` files.
- [ ] When `--output` does not end in `.gz`, the output is unchanged: indented, sorted, plain JSON.
- [ ] Output is written to a temporary file in the same directory and moved into place with `os.replace`, so a failed or interrupted build never leaves a truncated file at `--output`.
- [ ] Offline unit tests in `backend/packages/training/tests/` cover the round trip, deterministic bytes, plain-JSON output, and the atomic write (no partial file when serialization fails).

## Out of scope
- Loading the gzip file at runtime (story 109).
- Changing the schema, counts, or `--min-count` pruning.
- Other compression formats (xz, zstd).
- Committing generated data to the repository.
