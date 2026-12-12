status: approved
approved_by: David Bracewell
approved_hash: 8c7be76ba940cff3216887f03bb31f3588e9c636b99ed161a406f1eee6faa76d

# 107-quoted-second-person-addressee Resolve quoted "you" to the person addressed
Depends on: 103-quoted-first-person-coref

## User story
As a Lang3s analyst, I want "you" inside a quote to resolve to the person being spoken to when the text names them, so that the entities I explore show who a statement was aimed at.

## Acceptance criteria
- [ ] When the speech verb has a direct object, that object is the addressee. In `"You are wrong," Boris Johnson told Keir Starmer.`, `You` resolves to `Keir Starmer`.
- [ ] `you`, `your`, `yours` and `yourself` inside a quote with an addressee all resolve to the addressee.
- [ ] A quote with no addressee leaves `you` unresolved, and `you` never resolves to the speaker. In `"You never know," said Boris Johnson.`, `You` has no coreference.
- [ ] `you` outside any quote keeps today's behaviour.

## Out of scope
- Plural or generic `you`, and addressees named only in an earlier sentence.
- First-person pronouns (stories 103 to 106).
