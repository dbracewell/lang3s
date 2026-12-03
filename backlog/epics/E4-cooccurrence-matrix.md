# E4 Annotation co-occurrence matrix

## Goal
Users can see which annotations appear together in the same sentence, for example which people co-occur with which organizations, as chart-ready data and as a heatmap.

## Approach
- **The unit of co-occurrence is a sentence:** `(document_id, sentence_id)`, plus `job_id` until E2 removes it.
- **Items are a column from an allowlist:** `value`, `type` or `mapping`, and `node` once E3 lands. Items are de-duplicated per sentence, so an item that appears twice in a sentence still counts once.
- **Only the top N items are paired.** The query keeps the `top` most frequent items, then self-joins on the sentence with `a.item < b.item`, so each unordered pair is counted once.
  - The result is tidy rows, `{item_a, item_b, count}`, sorted by `count` descending, then `item_a` and `item_b`. (`source` is avoided because it is already an annotation column, story 060).
  - The frontend pivots these rows into a matrix, and the same rows can later feed a chord or network chart.
- **Bounded:** `top` is capped at 200 (default 50) and `min_count` is at least 1. The 053 memory limit and concurrency slots still apply.

## Stories
- 068-analytics-cooccurrence-api: `GET /analytics/annotations/cooccurrence` returning `{item_a, item_b, count}` rows.
- 069-analytics-cooccurrence-heatmap-page: a heatmap test page at `/analytics/cooccurrence`.

## Correctness dependency
Counts are only correct if each document appears once in the snapshot.
- **Today:** this holds, because duplicate document IDs are rejected.
- **After E2:** reannotation replaces documents, so the old annotations must disappear from the snapshot. E2 enforces that by merging the rebuild (059) before replace mode (061).

So E4 doesn't need to wait for E2, but E2 must keep that order.

## Out of scope
- Co-occurrence within a window of tokens or across a whole document. A `scope` parameter could add these later.
- Statistical association measures (PMI, lift). Possibly a follow-up once raw counts are in use.
- Directed or typed relations (event frames).

## Depends on
E1. Optional: E3, for `by=node`.
