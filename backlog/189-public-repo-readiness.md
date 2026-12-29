status: approved
approved_by: David Bracewell
approved_hash: 437c4efa5598931890fd24a769966049a186e365fd116549baec188b73034268

# 189-public-repo-readiness Check the repository before it becomes public
Depends on: none

## User story
As the maintainer, I want the repository and its history checked so that making it public does not expose anything private.

## Context
Making the repository public exposes every commit, branch, pull request and issue. This is an audit, so it needs no new automated tests. Only the maintainer changes the visibility.

## Acceptance criteria
- [ ] A secret scanner runs over every branch and the full history. The pull request lists each finding with its file, commit and outcome, and never the secret itself.
- [ ] Any real secret found is listed for the maintainer to replace before the repository becomes public.
- [ ] The history is checked for licensed corpora, model files, databases and personal data, and the result is listed.
- [ ] Pull request text, issues and workflow logs are checked for secrets and private paths, and the result is listed.
- [ ] `README.md`, `LICENSE` and `SECURITY.md` are correct for a public reader, including how to report a vulnerability. They credit FrameNet, with its website and a publication, for `event_lexicon.json` and `verb_ontology.json`.
- [ ] Workflows started by a pull request from a fork get no secrets and only read permission.
- [ ] The pull request ends with a checklist for the maintainer: branch protection, secret scanning, private vulnerability reporting, stale branches to delete, the repository rename (including freeing the name if the older public repository holds it), and the visibility change.

## Out of scope
- Changing the visibility.
- Rewriting history. If the audit finds a need for it, the maintainer decides.
