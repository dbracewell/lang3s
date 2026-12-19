status: approved
approved_by: David Bracewell
approved_hash: b4cc45613074b61e246a7c07006538620dc86c20ccf68bcb9890148ba4a02114

# 140-coref-neural-ambiguous-surname Keep the neural pass from linking an ambiguous surname
Depends on: none

## User story
As an analyst, I want "Coach Smith" left unlinked when both "John Smith" and "Mary Smith" appear earlier, so that two different people who share a surname are never counted as one. The head-match sieves already skip such an ambiguous surname, but the neural pass links "Coach Smith" to "Mary Smith" with high confidence.

## Acceptance criteria
- [ ] The ambiguous-surname rule now in `sieve_head_match` (a bare surname, or a title plus a surname, that is shared by two or more earlier compatible clusters naming persons with different given names) lives in one function that both the head-match sieves and `iter_anaphor_examples` call.
- [ ] `iter_anaphor_examples` yields no example for an anaphor that the rule finds ambiguous, so the neural pass never scores or merges it, and the trainer never trains on it.
- [ ] For benchmark document `trap-01` ("John Smith ... Mary Smith ... Coach Smith said ... Mary Smith said ..."), a fake ranker that scores "Mary Smith" above the no-antecedent score leaves "Coach Smith" out of Mary Smith's cluster after `HybridCorefPipeline.run`.
- [ ] A surname with a single earlier full name ("John Smith ... Coach Smith", with no other Smith) is still yielded as an anaphor and can be merged by the neural pass.
- [ ] The head-match sieve tests and the story 116 benchmark gate pass unchanged.

## Out of scope
- Resolving an ambiguous surname to the correct person (for example through a later "his" or a gendered title). It stays unlinked.
- Other precision traps.
- Retraining the ranker. The feature fingerprint already invalidates cached training examples when coref source files change.
