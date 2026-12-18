status: approved
approved_by: David Bracewell
approved_hash: ceff6eb1ba78e8b90d435c3c5b620a3f5abcdaed933534d22cc941e11b03f949

# 133-coref-non-referring-mentions Keep "there", relative pronouns, and demonstratives out of coref entity annotations
Depends on: none

## User story
As an analyst using the entity list, I want coreference to stop creating entities for words that do not name anything, such as existential "there" and relative "which", so that the entity list does not count "THERE", "WHICH", "THAT", or "WHAT" as people.

## Acceptance criteria
- [ ] Existential "there" ("There are no plans", "there is a risk") is not a coref mention: after `HybridCorefPipeline` runs, it has no entity annotation, and its tokens carry no `Metadata.COREF`.
- [ ] The coref step creates no new entity annotation over a relative pronoun ("which", "that", "who", "whom", "whose" introducing a relative clause), a demonstrative pronoun ("this", "that", "these", "those"), or "what". For "The plan, which ministers backed, failed", no entity annotation covers "which".
- [ ] A cluster that holds a proper-name or nominal mention is never named by existential "there", a relative or demonstrative pronoun, or "what". For "The problem is that ...", where "that" and "The problem" corefer, the cluster is named "The problem".
- [ ] Personal pronouns ("he", "she", "they", "their", "it") in a multi-mention cluster still get entity annotations and coref stamps, as they do today.
- [ ] Entity annotations that the NER step created are never removed or retyped to the cluster type by the coref step because of this change.
- [ ] The story 116 benchmark gates still pass.

## Out of scope
- How clusters are named (story 132) and wrong pronoun merges (story 134).
- Pleonastic "it", which is already filtered.
- Changes to NER, to the analytics entity queries, or to the frontend.
