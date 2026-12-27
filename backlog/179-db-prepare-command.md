status: approved
approved_by: David Bracewell
approved_hash: dbb46ffb7ea852da2e2fa0827a6ead63be13991d11fc7306d40894edb177df04

# 179-db-prepare-command One command that creates or migrates the database
Depends on: none

## User story
As an operator, I want one command that brings any Lang3s database up to date so that containers can run it on every start.

## Context
`db push` builds an empty database from the models and stamps it at the Alembic head. `alembic upgrade head` migrates an existing one, but on an empty database the baseline creates today's tables and then `0011` and `0012` add columns that already exist. A container cannot know in advance which one to run.

## Acceptance criteria
- [ ] On an empty database, `python -m lang3s.services.db prepare` creates the schema, loads the default ontology, stamps the Alembic head and exits 0.
- [ ] On a database stamped at an older revision, it applies the missing migrations in order, keeps existing rows and exits 0.
- [ ] On a database already at the head, it changes nothing and exits 0. Ontology entries a user deleted are not added back.
- [ ] On a database that has Lang3s tables but no Alembic revision, it changes nothing, exits 1, and logs that the database must be stamped by hand.
- [ ] On a database stamped at a revision this version does not know, it changes nothing, exits 1, and logs that the database belongs to a newer version.
- [ ] When two copies run at once, one waits for the other and both exit 0.
- [ ] If the database is not reachable yet, it retries for up to 60 seconds, then exits 1.
- [ ] If a migration fails, it exits 1 and logs the revision and error class, never the database URL or password.

## Out of scope
- Changing `db push`, `db:update` or existing migrations.
- Downgrades and backups (192-upgrade-with-backup).
