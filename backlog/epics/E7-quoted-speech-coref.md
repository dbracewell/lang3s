# E7 Quoted speech coreference

## Goal
Resolve first-person pronouns in reported speech to the person who said them. Today the pronoun resolver in `nlp/pipeline/coref/_hobbs.py` cannot do this. Person agreement only lets `I` link to another first-person pronoun, the search only looks left, and nothing in the package knows what a quotation is. As a result:
- `"I think we should leave," said Boris Johnson.` leaves `I` unresolved.
- `"I will win," said Boris Johnson. "I disagree," replied Keir Starmer.` links Starmer's `I` to Johnson's `I`.

## Approach
Before Hobbs runs, a speaker-attribution step finds quote spans across the whole document and attributes each one to a speaker. A quote can span several spaCy sentences. The main signal is the dependency parse: the quoted clause is a `ccomp` or `parataxis` of a speech verb whose `nsubj` is the speaker. Singular first-person pronouns inside an attributed quote then resolve to the speaker's noun phrase. That noun phrase is followed through the existing antecedent chain, so `"...," he said` still ends at the name. Speech verbs are a per-language lexicon on the language object, next to `common_person_titles`.

## Stories
- `103-quoted-first-person-coref`: Quote detection and speech-verb attribution. Singular first person in a quote resolves to the speaker.
- `104-quoted-first-person-speaker-isolation`: First-person pronouns from different speakers never join the same cluster.
- `105-quote-attribution-extended-forms`: "According to X", `X: "..."`, split quotes, continuation quotes and multi-paragraph quotes.
- `106-unquoted-direct-speech-coref`: Direct speech without quote marks and transcript speaker labels, without misreading indirect speech.
- `107-quoted-second-person-addressee`: `you` in a quote resolves to the addressee of *told* or *asked*.
