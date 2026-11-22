status: approved
approved_by: David Bracewell
approved_hash: 5cffb20715ce0073e66fb540888edec1292dff8932a052fd853c771309dd9f86

# 009-ontology-seed db:push loads the entity and verb ontologies into Postgres
Depends on: 008-db-push

## User story

As a Lang3s developer, I want `pnpm db:push` to load `entity_ontology.json` and `verb_ontology.json` into the `ontology` tables without overwriting rows that already exist, so that a new database has the default ontology and edits made through the API survive a re-run.

## Acceptance criteria

- [ ] After creating tables and partitions, `push` loads the ontology built by `json_ontology_provider()` from `lang3s.nlp.ontology`. Each node, including the `ALL` root, becomes one `ontology` row with its name, description, color, properties, `parent_id`, and an ltree `path` from `ALL`. Each non-empty mapping becomes one `annotation_ontology_mappings` row.
- [ ] On an empty database, every node from both files is inserted, and each row's parent is the row of its parent in the JSON. Empty-string mappings, such as those under `NORP`, are skipped.
- [ ] Nodes are matched by `name`. An existing row is never updated: an edited description or color stays. A missing node is inserted under its parent's existing row. A missing mapping is added to the existing node it belongs to.
- [ ] Running the load twice inserts nothing the second time.
- [ ] If the JSON has a duplicate node name, or a node whose parent can't be found, the load raises an error naming the node, and nothing from that run is committed.
- [ ] `pnpm db:seed` runs the load on its own, through `LANG3S_ENV_FILE=../.env uv run python -m lang3s.services.db seed-ontology`. `backend/README.md` documents it and the add-missing-only behaviour.

## Out of scope

- Editing the ontology JSON files or the ontology models.
- Removing rows that are no longer in the JSON.
- Changing the ontology API routes or `db_ontology_provider`.
