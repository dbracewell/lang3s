# E12 Hybrid search

## Goal
A user can search the whole corpus from one place, by keyword and by meaning, and find documents, sentences, topics and KB entities. A search can combine keywords, topics, KB entities and "similar to this" examples.

## Current behaviour (why this epic exists)
- There is no search API or search page. `/documents` filters by one exact topic name and one KB entity id. `/kb` matches names by substring.
- Postgres already has the indexes: PGroonga on `texts.content` and `text_annotations.content`, and HNSW on the embeddings of texts, annotations, topics and KB entities.
- `SearchRepository` and `TextRepository.full_text_sentence_search` hold parts of a search, but no route uses them.
- The API process never embeds text. Only the annotation worker loads `Embedder`.

## Target design
### What a search contains
A search is a list of criteria. Projects (E13) save the same list.

| Criterion | Matches a document when | Ranked by |
| --- | --- | --- |
| Text | a sentence matches the words (with `AND`, `OR`, `NOT`, brackets and quoted phrases), or is close in meaning | keyword rank and vector rank |
| Topic | a sentence is assigned to the topic | number of matching sentences |
| KB entity | a mention is linked to the entity | number of mentions |
| Similar document | its embedding is close to that document's | similarity |
| Similar sentence | it has a sentence close to that sentence | similarity |

- **Combining:** each criterion gives a ranked list, and the lists are merged with reciprocal rank fusion (RRF), which needs no score calibration. By default a document may match any criterion, and matching more of them ranks it higher. A criterion can be marked as required.
- **Sentences first:** text is searched in sentences, and documents take their rank from their best sentences. Every document result can then show why it matched. This also avoids favouring long documents, because PGroonga does not adjust for length.
- **How many results:** keyword, topic and entity matches are complete. Meaning-based matches are the closest ones above a minimum similarity, up to a fixed limit, because every document is somewhat similar to every query.
- **Topics and KB entities** are also results: they are found by name, alias and embedding, and can be added to the search as criteria.

### Keyword ranking
Tested on 2026-12-31 with PGroonga 4.1.1 in our own Postgres image, on a hash-partitioned table like `text_annotations`:

| Finding | Consequence |
| --- | --- |
| The default score only counts occurrences: "minister" four times beats a sentence with both "zeppelin" and "minister" | Do not use the default score |
| `scorer_tf_idf` puts the sentence with both words first and works across partitions | Use it. It is close to BM25, but has no length adjustment |
| Japanese, phrases in quotes and upper case match correctly | No change needed |
| "minist" matches "minister", because the current tokenizer splits words into letter pairs | Short words will match inside longer ones. Compare a word-based tokenizer in 205 |
| Unbalanced quotes and unknown columns return no rows, not an error | Still escape the input, so that operators in it do nothing unexpected |

PGroonga also handles `OR`, exclusion and brackets correctly across partitions, but reads `AND` and `NOT` as words. The API therefore parses the query itself (204).

### Query embeddings
- The API loads `Embedder` once and runs it outside the event loop. This adds the embedding model's memory to the API process.
- The old search head was removed in 196 because of its training data, not because the need went away. Users type short lower-case fragments. 205 measures whether the main model handles those badly before anyone trains a new head.

## Search quality measured on MIRACL (205, 2026-12-31)
Sample: seed 0, all questions of the `dev` split (en 799, es 648, ja 860), about 27,000 passages per language, `miracl/miracl` at `5be20db`, `miracl/miracl-corpus` at `d921ec7`. No search failed. The commands are in `backend/README.md`.

"Short" is the question in lower case without punctuation or question words. "All" needs every word in one sentence, as the API does today. "Any" joins the words with `OR`. "Current" is `TokenBigramSplitSymbolAlphaDigit`; the word-based tokenizers are `TokenBigram` and `TokenMecab`.

nDCG@10, as written → short:

| Mode | Words | Tokenizer | en | es | ja |
| --- | --- | --- | --- | --- | --- |
| semantic | - | - | .447 → .261 (-.186) | .432 → .298 (-.134) | .239 → .209 (-.029) |
| keyword | all | current | .000 → .166 (+.166) | .000 → .070 (+.070) | .000 → .024 (+.024) |
| keyword | all | `TokenBigram` | .000 → .131 (+.131) | .000 → .053 (+.053) | .000 → .024 (+.024) |
| keyword | all | `TokenMecab` | .000 → .128 (+.128) | .000 → .053 (+.053) | .000 → .024 (+.024) |
| keyword | any | current | .072 → .153 (+.081) | .017 → .050 (+.033) | .013 → .106 (+.092) |
| keyword | any | `TokenBigram` | .238 → .362 (+.124) | .157 → .322 (+.166) | .013 → .107 (+.093) |
| keyword | any | `TokenMecab` | .251 → .372 (+.122) | .198 → .364 (+.166) | .013 → .104 (+.091) |
| **hybrid (today)** | all | current | .447 → .356 (-.091) | .432 → .333 (-.099) | .239 → .221 (-.017) |
| hybrid | all | `TokenBigram` | .447 → .334 (-.113) | .432 → .327 (-.105) | .239 → .221 (-.017) |
| hybrid | all | `TokenMecab` | .447 → .332 (-.115) | .432 → .328 (-.104) | .239 → .221 (-.017) |
| hybrid | any | current | .424 → .363 (-.061) | .377 → .336 (-.041) | .246 → .279 (+.032) |
| **hybrid (chosen)** | any | `TokenBigram` | .504 → .458 (-.046) | .477 → .484 (+.007) | .247 → .279 (+.033) |
| hybrid | any | `TokenMecab` | .508 → .455 (-.053) | .487 → .492 (+.005) | .246 → .277 (+.030) |

recall@100, as written → short. Semantic search returns at most 200 sentences, as in the API, which limits its recall:

| Mode | Words | Tokenizer | en | es | ja |
| --- | --- | --- | --- | --- | --- |
| semantic | - | - | .857 → .679 (-.178) | .853 → .707 (-.146) | .614 → .566 (-.048) |
| keyword | all | current | .000 → .188 (+.188) | .000 → .060 (+.060) | .000 → .021 (+.021) |
| keyword | all | `TokenBigram` | .000 → .143 (+.143) | .000 → .043 (+.043) | .000 → .021 (+.021) |
| keyword | all | `TokenMecab` | .000 → .139 (+.139) | .000 → .043 (+.043) | .000 → .021 (+.021) |
| keyword | any | current | .326 → .557 (+.231) | .113 → .251 (+.138) | .036 → .243 (+.207) |
| keyword | any | `TokenBigram` | .677 → .889 (+.212) | .545 → .764 (+.219) | .037 → .245 (+.208) |
| keyword | any | `TokenMecab` | .694 → .894 (+.200) | .587 → .802 (+.215) | .037 → .224 (+.187) |
| hybrid | all | current | .857 → .743 (-.114) | .853 → .730 (-.123) | .614 → .572 (-.042) |
| hybrid | all | `TokenBigram` | .857 → .729 (-.129) | .853 → .725 (-.128) | .614 → .572 (-.042) |
| hybrid | all | `TokenMecab` | .857 → .729 (-.129) | .853 → .726 (-.127) | .614 → .572 (-.042) |
| hybrid | any | current | .846 → .803 (-.043) | .798 → .705 (-.093) | .635 → .695 (+.060) |
| hybrid | any | `TokenBigram` | .911 → .922 (+.011) | .870 → .892 (+.022) | .635 → .699 (+.063) |
| hybrid | any | `TokenMecab` | .909 → .924 (+.015) | .880 → .904 (+.024) | .638 → .686 (+.048) |

Share of passages kept by a minimum similarity: relevant / judged irrelevant / random other passages. A passage counts by its closest sentence. The judged irrelevant passages were picked by search systems, so they are hard to tell apart; the random ones show how much noise gets in.

| Form | Minimum | en | es | ja |
| --- | --- | --- | --- | --- |
| as written | 0.20 | .996 / .962 / .170 | .998 / .993 / .230 | .998 / .992 / .308 |
| as written | 0.25 | .993 / .940 / .090 | .996 / .986 / .130 | .994 / .978 / .200 |
| as written | 0.30 | .985 / .910 / .046 | .989 / .968 / .071 | .984 / .953 / .125 |
| as written | 0.35 | .966 / .866 / .023 | .971 / .940 / .037 | .958 / .911 / .076 |
| as written | 0.40 | .929 / .812 / .011 | .955 / .896 / .019 | .926 / .852 / .045 |
| as written | 0.45 | .886 / .735 / .005 | .918 / .830 / .009 | .865 / .768 / .026 |
| as written | 0.50 | .819 / .639 / .002 | .854 / .732 / .004 | .785 / .647 / .014 |
| as written | 0.55 | .731 / .520 / .001 | .751 / .608 / .002 | .693 / .509 / .008 |
| as written | 0.60 | .612 / .384 / .000 | .617 / .468 / .001 | .573 / .380 / .004 |
| as written | 0.65 | .459 / .253 / .000 | .445 / .317 / .000 | .430 / .250 / .002 |
| as written | 0.70 | .302 / .143 / .000 | .270 / .184 / .000 | .272 / .141 / .001 |
| short | 0.20 | .971 / .933 / .180 | .986 / .978 / .228 | .997 / .990 / .335 |
| short | 0.25 | .944 / .891 / .097 | .977 / .950 / .132 | .991 / .977 / .226 |
| short | 0.30 | .918 / .836 / .051 | .956 / .911 / .073 | .967 / .951 / .150 |
| short | 0.35 | .873 / .774 / .026 | .923 / .866 / .039 | .944 / .905 / .097 |
| short | 0.40 | .819 / .703 / .013 | .885 / .803 / .020 | .908 / .848 / .061 |
| short | 0.45 | .751 / .610 / .006 | .825 / .724 / .010 | .851 / .763 / .038 |
| short | 0.50 | .659 / .508 / .003 | .729 / .618 / .005 | .783 / .656 / .023 |
| short | 0.55 | .561 / .405 / .001 | .611 / .486 / .002 | .696 / .537 / .013 |
| short | 0.60 | .443 / .296 / .001 | .466 / .362 / .001 | .581 / .404 / .008 |
| short | 0.65 | .306 / .191 / .000 | .327 / .238 / .000 | .459 / .272 / .004 |
| short | 0.70 | .191 / .109 / .000 | .191 / .129 / .000 | .308 / .162 / .002 |

### Decisions
1. **Tokenizer: switch to `TokenBigram`, but only together with matching any word.** On short questions, hybrid search then rises from .356 to .458 (en), .333 to .484 (es) and .221 to .279 (ja). With all words required, a word-based tokenizer is slightly worse than the current one, because "minister" no longer finds "ministers". In hybrid search, `TokenMecab` is within .010 of `TokenBigram` in nDCG@10 and within .013 in recall@100, each ahead in some languages. It is better in Spanish keyword search (.364 against .322), but finds less in Japanese keyword search and depends on a dictionary.
2. **Minimum similarity: keep 0.35.** It keeps 96-97% of the relevant passages for questions as written and 87-94% for short ones, with 2-10% of the random ones. At 0.30, short questions gain 2-5 points of relevant passages, but about 1.5 to 2 times as many random ones get in. No minimum separates relevant from judged irrelevant passages; that is up to the ranking.
3. **Search head: needed by the rule set before the run**, which was a drop of more than .05 in semantic nDCG@10 on short questions in any language (en -.186, es -.134). Do it after decision 1 and measure again first: with any word and `TokenBigram`, short questions already score higher in hybrid search than full questions do in semantic search today. Part of the drop is also lost information ("when" or "who"), which no head can restore.

### Also found
- **Punctuation attached to a word breaks keyword search.** `taxes?` is searched as "taxes" followed by "?", so a query that ends in "?" finds nothing by keyword unless the text has the mark too. This is why "all" scores exactly .000 on English and Spanish questions as written, and it lowers "any" as well. In Japanese, searching the whole question as one phrase has the same effect. In a check with 40 questions per language and the question marks removed, "all" still scored at most .043, so requiring every word is a problem of its own.
- **Japanese keyword search is barely tested here.** Japanese has no spaces, so a whole question is searched as one phrase. These scores say little about the tokenizers. The short Japanese questions are also rougher, with leftover particles.
- A BM25 extension is not needed yet: the settings above come first.

## Measured again with any word and `TokenBigram` (220, 2026-12-31)
Same sample and commands as in 205, now with the query syntax of the API. A space means any word, and punctuation around words is ignored. No search failed.

nDCG@10, as written → short:

| Mode | Tokenizer | en | es | ja |
| --- | --- | --- | --- | --- |
| semantic | - | .447 → .261 (-.186) | .432 → .298 (-.134) | .239 → .209 (-.029) |
| keyword | `TokenBigram` (current) | .306 → .363 (+.057) | .277 → .322 (+.045) | .014 → .107 (+.093) |
| hybrid | `TokenBigram` (current) | .546 → .458 (-.088) | .556 → .483 (-.073) | .246 → .279 (+.033) |
| keyword | previous | .092 → .153 (+.061) | .040 → .051 (+.011) | .013 → .106 (+.092) |
| hybrid | previous | .450 → .363 (-.087) | .422 → .336 (-.086) | .246 → .279 (+.033) |
| keyword | `TokenMecab` | .325 → .372 (+.047) | .321 → .364 (+.044) | .014 → .104 (+.090) |
| hybrid | `TokenMecab` | .549 → .456 (-.093) | .566 → .492 (-.074) | .248 → .277 (+.029) |

recall@100, as written → short:

| Mode | Tokenizer | en | es | ja |
| --- | --- | --- | --- | --- |
| semantic | - | .857 → .679 (-.178) | .853 → .707 (-.146) | .614 → .566 (-.048) |
| keyword | `TokenBigram` (current) | .818 → .890 (+.072) | .723 → .764 (+.041) | .040 → .245 (+.205) |
| hybrid | `TokenBigram` (current) | .929 → .922 (-.007) | .917 → .891 (-.026) | .636 → .699 (+.063) |
| keyword | previous | .402 → .558 (+.156) | .214 → .250 (+.036) | .039 → .243 (+.204) |
| hybrid | previous | .853 → .803 (-.050) | .823 → .706 (-.117) | .636 → .695 (+.059) |
| keyword | `TokenMecab` | .826 → .894 (+.068) | .762 → .801 (+.039) | .042 → .224 (+.182) |
| hybrid | `TokenMecab` | .931 → .924 (-.007) | .927 → .904 (-.023) | .639 → .686 (+.047) |

- **The targets of 220 are met:** hybrid search on short questions scores .458 (en), .483 (es) and .279 (ja). The targets were .44, .46 and .26.
- **Questions as written gain too:** hybrid search rose from .447 to .546 (en) and from .432 to .556 (es). Before, keyword search found nothing for them. Japanese hardly changes (.239 to .246), because a question without spaces is still one long phrase.
- **Hybrid search now beats semantic search** in every language and form.
- **The tokenizer choice holds:** `TokenMecab` stays within .010 of `TokenBigram` in hybrid nDCG@10.

**Search head: postponed.** Semantic search is unchanged, so the rule of 205 still says that one could help. Hybrid search also still loses .088 (en) and .073 (es) on short questions. But short questions now score higher than full questions did before 220, and part of the remaining loss is missing information that no head can restore. Decide again once the search page (208) shows what people really type. A new head has to beat the hybrid scores above, not only those of semantic search.

## Stories (in order)
- 204-sentence-search-api: hybrid search over sentences, with highlighted matches.
- 205-search-relevance-check: compare keyword, vector and hybrid search on MIRACL (en, es, ja; Apache 2.0), including short lower-case queries. Decides the tokenizer, the minimum similarity and whether a search head is needed.
- 220-keyword-matching: match any word, ignore punctuation around words and switch to `TokenBigram` (decision 1 of 205), then measure again.
- 206-document-search-api: search documents by a list of criteria, with the sentences that matched.
- 207-topic-and-entity-search-api: find topics and KB entities by name, alias or meaning.
- 208-search-page: search box in the navigation bar and a results page with documents, sentences, topics and KB entities.
- 209-search-criteria-builder: add, remove and require topics, KB entities and text on the search page. The URL holds the search.
- 210-find-similar: "Find similar" on a document and on a sentence in the document viewer.

204 and 207 do not depend on each other. If 205 calls for a search head, that becomes its own story.

## Decisions (2026-12-31)
- Postgres does all the searching. A true BM25 extension or a separate search engine would mean another image or service to run, and is reconsidered only if 205 shows that keyword ranking is the weak part.
- Everyone with an account can search all documents, as documents are shared.

## Out of scope
- Chat or generated answers. They can build on 206 later.
- A reranking model.
- Filtering by document metadata.
- Excluding criteria ("not this topic").
