status: approved
approved_by: David Bracewell
approved_hash: 4109dc3a014482115927245f30849249a84a88dcc2e565d55c5d2eef35f2d1f3

# 078-analytics-topic-category Users can count and pair sentence topics
Depends on: 077-analytics-metadata-categories, 083-sentence-topic-assignments

## User story
As a Lang3s analyst, I want to count topics by sentence or document and pair them with other categories, so that I can see which entities and metadata values go with each topic.

## Acceptance criteria
- [ ] Snapshots gain `SENTENCE_TOPIC_SCHEMA` (`document_id`, `sentence_id`, `topic_id`, `topic_name`), read by `sources.sentence_topics(con, root)`. Topics change for the whole corpus at each finalization, so the current generation holds one corpus-wide topics directory instead of rows per job.
- [ ] After topic finalization in `on_annotation_job_complete` (which runs after the analytics publish), and in every rebuild, the topics directory of the current generation is replaced with a single rename under the analytics lock. It is written from `sentence_topics` joined to `topics` (story 083). A failed write is logged and leaves the previous directory in place.
- [ ] `category` (and `row_category` and `col_category`) accepts `topic` with `unit` `sentence` or `document`. `unit=mention`, or a `key`, returns 422 with an `ErrorDetail`.
- [ ] `item` is the topic id as a string and `label` is the topic name, so two topics with the same name stay separate.
- [ ] A sentence with no topic is not counted. A sentence with several topics counts once for each.
- [ ] Topics pair with every other category on sentences and documents. For example, topics against ontology nodes with `unit=sentence` counts the sentences that have the topic and an annotation in the node's subtree.
- [ ] Generations with no topic rows return no topic items, with `total` 0.
- [ ] Tests use Parquet fixtures and mocked Postgres rows, and cover replacing the topics directory after finalization and in a rebuild, a failed write, both units, a sentence with no topic and one with two, duplicate topic names, topic against node and topic against metadata pairings, the 422 cases and the empty case.

## Out of scope
- Storing topics or assignments in Postgres (stories 082 and 083), or changing the topic model.
- Frontend changes (stories 079 and 080).
