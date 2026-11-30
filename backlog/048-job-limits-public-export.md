status: approved
approved_by: David Bracewell
approved_hash: 80c526aeee41e22426aca3b3a461cafc577fd9252de24df52f4c6c6344c9c248

# 048-job-limits-public-export Export the annotation request limits from the core schema package
Depends on: none

## User story
As a Lang3s backend developer, I want the annotation request limits available from `lang3s.core.schema`, so that the services package and its tests do not import from the private module `lang3s.core.schema._job`.

## Acceptance criteria
- [ ] `from lang3s.core.schema import MAX_ANNOTATE_FILES_PER_REQUEST, MAX_ANNOTATE_TOTAL_CHARS` works, and both names are listed in `lang3s.core.schema.__all__`.
- [ ] The exported values are the same objects that `JobAnnotateRequest` uses to validate requests (500 files and 50,000,000 total characters today).
- [ ] No file under `backend/packages/services/` imports from `lang3s.core.schema._job` or `lang3s.core.schema._file`.
- [ ] The tests in `services/tests/test_job.py` that reject too many files or too many characters still pass, now importing the limits from `lang3s.core.schema`.

## Out of scope
- Changing the limit values or how `JobAnnotateRequest` validates them.
- Imports of private modules by `nlp` tests in their own package.
- Lint configuration to enforce private-module imports.
