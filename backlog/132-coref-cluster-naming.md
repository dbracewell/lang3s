status: approved
approved_by: David Bracewell
approved_hash: d9ec8b5a0234379219eedf51ebef0d16d47b37f7f892a31d0445c8a7722a872a

# 132-coref-cluster-naming Name each coref cluster by its clearest name, not by a pronoun or a padded span
Depends on: none

## User story
As an analyst using the entity list, I want each coreference cluster to be counted under its clearest name, so that "Tony Blair" gets one row with all of its mentions instead of its mentions being spread across rows such as "HE", "THEY", "Prime Minister Tony Blair", and "'lies' Tony Blair".

## Acceptance criteria
- [ ] When a cluster has no proper-name mention but has a nominal mention, the cluster is named by the nominal even when a pronoun comes first. For "He spoke first. The prime minister said...", where "He" and "The prime minister" corefer, every member's `Metadata.COREF` points to the entity over "The prime minister".
- [ ] When a cluster has several proper-name mentions, the name is a full name without leading title, role, adverb, or quoted words. {"Prime Minister Tony Blair", "Tony Blair", "Mr Blair", "he"} is named "Tony Blair", and {"Charity boss Gordon Lishman", "Gordon Lishman", "Mr Lishman"} is named "Gordon Lishman".
- [ ] When a cluster's only proper-name mentions carry leading non-name words, the name drops those words. {"even Mr Blair", "Mr Blair", "he"} is named "Mr Blair", and {"'lies' Tony Blair", "he"} is named "Tony Blair". Neither is named by the padded span.
- [ ] A cluster whose mentions are all pronouns is still named by its earliest mention, as it is today. Existing NER entity annotations keep their spans, and every non-name member of a named cluster gets `Metadata.COREF` and `Metadata.COREF_TEXT` for the chosen name.
- [ ] Across the story 116 benchmark fixture, no cluster that holds a proper-name or nominal mention is named by a pronoun after `HybridCorefPipeline` runs.
- [ ] The story 116 benchmark gates still pass.

## Out of scope
- Which mentions are clustered together (stories 133 and 134 cover mention detection and wrong merges).
- Merging same-name clusters across documents, and changes to the analytics entity queries or the frontend.
- Retraining the neural ranker or changing the gender lexicon.
