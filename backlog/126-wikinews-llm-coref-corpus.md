status: approved
approved_by: David Bracewell
approved_hash: 18b3e7fd4777460ad5ff704f24f6b8f8b776edbfb56404a138054daff5171e6a

# 126-wikinews-llm-coref-corpus Build an LLM-annotated Wikinews coreference corpus
Depends on: 125-coref-ranker-training

## User story
As an NLP developer, I want a command that collects Wikinews articles and has an LLM mark their coreference chains, so that the coref ranker gets more news-genre training data under a license that allows redistributing trained weights.

## Acceptance criteria
- [ ] `python -m lang3s.training.coref.build_wikinews_coref` reads English Wikinews articles from a pinned dump or dataset (not live page scraping), selects them with seeded hash sampling as in story 120, and records the source, dump date, license (CC BY 2.5), seed, and counts in `PATH.meta.json`.
- [ ] Each article is annotated through `lang3s.ml.agent.get_agent` with a structured output of mention spans and cluster ids, and written as JSONL in the same inline `m`-tag format (a `c` attribute holding the cluster id) that story 125's reader accepts, plus the model name and article id.
- [ ] An annotation is rejected, counted, and logged when removing the markup does not reproduce the article text exactly, tags are unbalanced or overlap, or a cluster joins a `PERSON` mention with an `ORG` or `GPE` mention (the error seen in the existing synthetic data, such as `Elon Musk` with `X Corp`).
- [ ] The command resumes: articles already in the output are skipped, and output is appended atomically per article so an interrupted run loses at most one article.
- [ ] Offline unit tests use a fake article source and a fake agent, and cover sampling, the markup round trip, each rejection rule, resume, and metadata; no network or LLM calls.

## Out of scope
- Training the ranker on the result (story 125).
- Human adjudication of annotations.
- Repairing the existing synthetic reddit corpus.
