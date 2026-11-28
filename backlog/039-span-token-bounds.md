status: approved
approved_by: David Bracewell
approved_hash: f2357695aa9558e51d5f8237133d642256b8981afe5f489fdfb003aed2479b9c

# 039-span-token-bounds Spans and event arguments cover exactly the right tokens
Depends on: none

## User story
As a Lang3s user, I want found spans, entities and event arguments to cover exactly the right tokens so that extractions don't pick up an extra word or the wrong kind of phrase.

## Acceptance criteria
- [ ] `Text` gets a way to look up the token for an end offset that snaps backward over whitespace (for example `get_token_for_char_offset(offset, snap="backward")`). `find()` and `pipeline/ner.py` use it for end offsets.
- [ ] `text.find("New York ")` in "I love New York City" covers "New York" only, and a span ending on whitespace never includes the next token.
- [ ] Start offsets that fall on whitespace still snap forward, as they do today.
- [ ] `get_clean_np_span` in `pipeline/event/_extractor.py` uses a phrase chunk only when its value is `NP`. Otherwise it falls back to the head token's subtree span.
- [ ] For "The city was attacked by the senator", the agent argument is "the senator", not "by the senator".
- [ ] When several entities overlap the head token, `get_clean_np_span` picks the one containing the head token with the longest span.
- [ ] Nlp tests cover each criterion above with hand-built documents. No model is downloaded.

## Out of scope
- Changing the NER overlap-removal rule.
- Retraining the heavy tagger.
