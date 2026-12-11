status: approved
approved_by: David Bracewell
approved_hash: 9648877b4f55ca02c456467a21550b4a4cf3f2ccbfc5420ff718c0c24fcebe4d

# 103-quoted-first-person-coref Resolve quoted "I" to the speaker named by a speech verb
Depends on: none

## User story
As a Lang3s analyst, I want first-person pronouns inside a quotation to resolve to the person who said it, so that the entities I explore include what people said about themselves.

## Acceptance criteria
- [ ] After coref runs, `I` in each of these sentences has `Metadata.COREF_TEXT` equal to the speaker shown:
  - `"I think we should leave," said Boris Johnson.` → `Boris Johnson`
  - `"I think we should leave," Boris Johnson said.` → `Boris Johnson`
  - `Boris Johnson said: "I think we should leave."` → `Boris Johnson`
  - `"I won't resign," the prime minister told reporters.` → `the prime minister`
- [ ] `I`, `me`, `my`, `mine` and `myself` inside an attributed quote all resolve to the speaker. A quote that spaCy splits into several sentences counts as one quote. In `Boris Johnson said, "I am tired. My team is tired."`, both `I` and `My` resolve to `Boris Johnson`.
- [ ] When the speaker is a pronoun, the quoted `I` resolves to that pronoun's antecedent. In `Boris Johnson arrived late. "I am sorry," he said.`, `I` resolves to `Boris Johnson`.
- [ ] `we`, `us`, `our`, `ours` and `ourselves` inside a quote never resolve to the speaker.
- [ ] Straight (`"`) and curly (`“ ”`) double quotes are both recognised. A quote with no closing mark gets no speaker, and its first-person pronouns keep today's behaviour.
- [ ] Speech verbs come from a `speech_verbs` property on the language object. The English set includes at least `say`, `tell`, `add`, `reply`, `ask`, `claim`, `insist`, `warn`, `explain`, `write` and `tweet`. A sentence whose verb is not a speech verb, such as `"I agree," Boris Johnson laughed.`, leaves `I` unresolved.

## Out of scope
- Preventing different speakers' first-person pronouns from merging (story 104).
- "According to X", colon labels, split quotes and continuation quotes (story 105).
- Speech without quote marks (story 106) and second person `you` (story 107).
- Retraining or changing the neural noun-phrase ranker in `_indoc_coref.py`.
