status: approved
approved_by: David Bracewell
approved_hash: 349974bc55780ef1501a6ec7cc6f314aee05e01bf4f57b049ed8a52ae79ec469

# 112-sieve-head-match-passes Implement Stanford strict, proper, and relaxed head-match sieves
Depends on: 111-sieve-precise-constructs

## User story
As an NLP developer, I want Stanford Strict Head Match, Proper Head Noun Match, and Relaxed Head Match sieves with a compatible-modifiers guard, so that shortened noun phrases and partial proper names corefer across sentences without over-merging distinct entities.

## Acceptance criteria
- [ ] The Strict Head Match sieve merges two clusters when the anaphor's head matches any mention head in the antecedent cluster, all non-stopword content words of the anaphor appear in the antecedent cluster, modifiers are compatible, and no i-within-i containment exists.
- [ ] A shared compatible-modifiers guard rejects merges when anaphor and candidate carry conflicting numeric, directional, geographic, or proper-name modifiers (`"North Korea"` vs `"South Korea"`, `"First National Bank"` vs `"Second National Bank"`, `"John Smith"` vs `"Jane Smith"`).
- [ ] The Proper Head Noun Match sieve merges proper-noun mentions sharing the same head word with compatible modifiers and compatible entity types (`"Senator Barack Obama"` with `"Obama"`, `"Eliot Spitzer"` with `"Mr. Spitzer"`).
- [ ] The Relaxed Head Match sieve merges a mention whose head appears anywhere inside an antecedent cluster's text when their non-empty entity types match, word inclusion holds, and modifiers are compatible (`"Silicon Valley Bank"` with `"the bank"`, `"Sanders"` with `"Bernie Sanders"`).
- [ ] Head-match passes traverse candidate clusters in discourse recency and left-to-right salience order, checking closest preceding sentences first.
- [ ] Multi-sentence unit tests verify positive head-match merges and negative modifier-conflict traps without loading `coref.pt`.

## Out of scope
- Pronoun resolution and quote/speaker passes (story 113).
- Neural semantic ranker fallback and pipeline orchestration (story 114).
- CoNLL evaluation metrics (story 115).
