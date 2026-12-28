status: approved
approved_by: David Bracewell
approved_hash: 8c636d808bf2334216d4d09b060edbb609b79ee7813729d6709c3cf7f2f8d8b0

# 185-postgres-image Postgres image with PGroonga and pgvector
Depends on: none

## User story
As an operator, I want a ready-made Postgres image so that multilingual and vector search work without installing extensions.

## Context
`docker/postgres/` holds a draft. Its `CMD` is in exec form, so the `${...}` settings are never expanded, and it uses the unit `gb`, which Postgres rejects. Its init script creates an Inngest database and user that nothing uses, and the script is not copied into the image.

## Acceptance criteria
- [ ] The image builds for linux/amd64 and linux/arm64 with pinned versions of Postgres 17, PGroonga and pgvector, and needs no build arguments.
- [ ] A new container accepts connections, and `vector`, `pgroonga` and `ltree` can be created in the `lang3s` database.
- [ ] A PGroonga search finds a word in Japanese, Spanish and English text.
- [ ] `maintenance_work_mem` and the number of parallel maintenance workers can be set when the container starts. The defaults work on a machine with 8 GB of memory.
- [ ] The password is read from a secret file. The container does not start a new database without one.
- [ ] Nothing creates or refers to Inngest.
- [ ] Data is still there after the container is replaced.

## Out of scope
- Replication and managed backups.
- Major version upgrades.
