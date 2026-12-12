status: approved
approved_by: David Bracewell
approved_hash: 7c1ad94e3dff7581a172dcbf234a9edd52c3f9da4e446e1afd46914d7473f1ad

# 105-quote-attribution-extended-forms Attribute quotes in common news forms without a speech verb next to them
Depends on: 104-quoted-first-person-speaker-isolation

## User story
As a Lang3s analyst, I want quotes written in common news styles to be credited to their speaker, so that first-person pronouns in those quotes resolve too.

## Acceptance criteria
- [ ] "According to" names the speaker. In `According to Boris Johnson, "I never lied."`, `I` resolves to `Boris Johnson`.
- [ ] A name followed by a colon names the speaker. In `Johnson: "I never lied"`, `I` resolves to `Johnson`.
- [ ] Both parts of a split quote get the same speaker. In `"I," he said, "think we should go."`, `I` resolves to the antecedent of `he`. In `Boris Johnson paused. "I," he said, "think we should go."`, that is `Boris Johnson`.
- [ ] A quote with no attribution, coming straight after an attributed quote in the same paragraph, takes that quote's speaker. In `"I am tired," Johnson said. "My team needs a rest."`, `My` resolves to `Johnson`. After a paragraph break, the unattributed quote gets no speaker.
- [ ] A quote that runs over several paragraphs, where each paragraph opens with a quote mark and only the last one closes it, counts as one quote with one speaker.
- [ ] A speech verb joined to another verb by "and" takes that verb's subject as the speaker. In `Boris Johnson stood up and said, "I will not resign."`, `I` resolves to `Boris Johnson`.

## Out of scope
- Guessing who is speaking in back-and-forth dialogue with no attribution.
- Single-quote (`' '`) and guillemet (`« »`) quotes, unless they cost nothing extra.
