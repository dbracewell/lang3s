status: approved
approved_by: David Bracewell
approved_hash: 82033ef963fd567a2381f57d09a0cc2a35e203084bcfe1557c6e637f6cab2242

# 104-quoted-first-person-speaker-isolation Keep different speakers' "I" in separate clusters
Depends on: 103-quoted-first-person-coref

## User story
As a Lang3s analyst, I want each speaker's first-person pronouns to stay with that speaker, so that one person's quotes are never credited to another person.

## Acceptance criteria
- [ ] In `"I will win," said Boris Johnson. "I disagree," replied Keir Starmer.`, the first `I` resolves to `Boris Johnson` and the second resolves to `Keir Starmer`. They never resolve to each other.
- [ ] A first-person pronoun inside a quote never takes a first-person pronoun from a different quote as its antecedent, including when its own quote has no speaker. In `"I will win," said Boris Johnson. "I am not so sure."`, the second `I` does not resolve to `Boris Johnson` or to the first `I`.
- [ ] First-person pronouns outside any quote still resolve to each other as they do today. In `I moved to London in 2010. My flat was small.`, `My` resolves to `I`.
- [ ] A first-person pronoun outside any quote never resolves to a first-person pronoun inside a quote, and the reverse also holds.

## Out of scope
- New ways of finding a quote's speaker (stories 105 and 106).
- Changes to how third-person pronouns are resolved.
