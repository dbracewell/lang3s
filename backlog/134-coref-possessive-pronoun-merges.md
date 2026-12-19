status: approved
approved_by: David Bracewell
approved_hash: 2f1797143676090b3ae0830a8ec5bccb23cb97e5e98e716e10377902079da42f

# 134-coref-possessive-pronoun-merges Resolve pronouns to the possessor, not to a possessive phrase
Depends on: none

## User story
As an analyst using the entity list, I want a pronoun after a phrase like "Mr Kennedy's tour" to link to "Mr Kennedy" and not to the tour, so that people's mentions are counted under the person and objects are not counted as people.

## Acceptance criteria
- [ ] For "Mr Kennedy's tour comes as he steps up campaigning.", "he" is in the same cluster as "Mr Kennedy" and not in the same cluster as "Mr Kennedy's tour".
- [ ] For "He pledged childcare would be a centrepiece of Labour's manifesto. They ...", where nothing else plural precedes "They", "They" is not clustered with "Labour's manifesto".
- [ ] A possessive phrase "X's Y" takes its gender, number, and animacy from its head "Y", not from the possessor "X". "Mr Kennedy's tour" is singular and inanimate, so "he" and "she" never resolve to it.
- [ ] "he", "she", "him", "her", "his", and "hers" never join a cluster whose non-pronoun mentions are all inanimate nominals.
- [ ] The story 116 benchmark gates still pass, with no new trap violations.

## Out of scope
- How clusters are named (story 132) and non-referring mentions (story 133).
- Retraining the neural ranker or changing the gender lexicon.
- Plural "they" over-merging that does not involve a possessive phrase (for example a charity, pensioners, and "fixed incomes" ending up in one cluster). Write a separate story if it still matters after this one.
