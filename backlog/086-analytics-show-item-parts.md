status: approved
approved_by: David Bracewell
approved_hash: 5e8290135cb43097a4cf08ad3573dcbcd48a686932c16a3f6c03062e1a174edb

# 086-analytics-show-item-parts Analysts choose which parts of an item are shown
Depends on: 085-analytics-node-paths-include-descendants

## User story
As a Lang3s analyst, I want to choose whether a node item is the node, the mention text, or both, and how a metadata item is labelled, so that I can count and pair what people actually wrote under a branch of the ontology.

## Acceptance criteria
- [ ] `GET /analytics/counts` takes an optional `show`. For `node` it is `node` (default, today's behaviour), `content` (one item per distinct annotation `value` among mentions under the chosen nodes) or `node_content` (one item per node and `value` pair, labelled node name, colon, value, for example `Person: Barack Obama`). Mentions with a null `value` are skipped.
- [ ] For the metadata categories, `show` is `value` (default), `key` or `key_value`. It changes only the `label` (for key `lang` and value `en`: `en`, `lang`, or `lang: en`); items and counts are unchanged.
- [ ] `topic` accepts only `show=name` (the default), and any `show` value not allowed for the category returns 422 with an `ErrorDetail`.
- [ ] `GET /analytics/cooccurrence` takes `row_show` and `col_show` with the same rules, applied to each axis.
- [ ] On both pages, a "Show" select appears for each axis: Node, Node:Content and Content for Ontology nodes; Key, Value and Key:Value for metadata; and no select for Topics. Changing it returns to the first page.
- [ ] Backend tests cover each `show` value per category, null values, and the 422 cases; browser component tests mock the API and cover the Show select. `pnpm run mutate` passes for the changed files.

## Out of scope
- Filtering items by text, or normalizing mention text (case, whitespace).
- Changes to the snapshot format.
