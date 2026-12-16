status: approved
approved_by: David Bracewell
approved_hash: 8de8b09993a6a7303bf25f4f1e828ffef93d8925024fe26c8e8da67cd60cac19

# 125-coref-ranker-training Train the FastCorefRanker from a reproducible command
Depends on: 122-gender-lexicon-coref-wiring, 124-wordnet-group-nouns

## User story
As an NLP developer, I want a command that trains `FastCorefRanker` from the coreference corpora in `coref_dataset` (OntoGUM, WikiCoref, and LLM-annotated JSONL), so that the ranker can be retrained whenever mention features change, such as the lexicon genders from story 122 and the group nouns from story 124.

## Acceptance criteria
- [ ] Readers load OntoGUM 3-column `.conll` files, WikiCoref CoNLL-2012 `.v4_gold_conll` files, and JSONL whose `generated_text` marks each mention inline with an `m` tag whose `c` attribute is the cluster id, into one document-and-cluster form. Documents whose text is masked (such as GUM reddit files of `___` tokens) are skipped and counted in the log.
- [ ] `python -m lang3s.training.coref.train_coref_ranker` takes `--input` (repeatable), `--output`, `--epochs`, `--seed`, and `--dev-fraction`, splits by document with the seed, and builds mention features with the inference `create_coref_mention` after the same `lang3s.nlp` tokenization, embedding, and NER steps, so training and inference features cannot drift.
- [ ] Group-noun mentions from story 124 get `gender_idx` `Plur` (4) in `create_coref_mention`, with no change to `GENDER_ANIMACY_MAP` or the checkpoint schema.
- [ ] The command writes `coref.pt` atomically with the existing keys (`embedding_dim`, `hidden_dim`, `max_distance_bins`, `model_state_dict`), loadable unchanged by `InDocumentCoref.load_coref_model`, and `coref.pt.metrics.json` with dev antecedent accuracy overall, per source, and per `gender_idx`, plus the seed and input list; two CPU runs with the same seed and data give identical metrics.
- [ ] Offline unit tests in `backend/packages/training/tests/` cover each reader (including a masked document), a few training steps on tiny fixtures with the embedding and NER steps mocked, the checkpoint round trip, determinism, and a missing input file failing before any model loads.
- [ ] The training package README lists each source with its license and the training command; no corpus or checkpoint is committed.

## Out of scope
- Building the Wikinews LLM-annotated corpus (story 126).
- Changing the `FastCorefRanker` architecture, `GENDER_ANIMACY_MAP`, or checkpoint schema.
- CoNLL MUC, B3, and CEAF scoring (story 115), and hyperparameter search.
