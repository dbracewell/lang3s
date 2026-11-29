status: approved
approved_by: David Bracewell
approved_hash: 732b9177d55b54e71c4ebf3e5d6fd3b2f49d42ca0538c32d21b767b62dab7ee9

# 046-ontology-dialog-test-race The ontology add-concept tests never fail because of a previous test
Depends on: none

## User story
As a Lang3s developer, I want the `AddConceptDialog` browser tests and the ontology stubs scan to pass or fail only on their own behavior so that an unrelated pull request's CI run is not failed by a race between tests.

## Acceptance criteria
- [ ] In `add-concept-dialog.svelte.test.ts`, no test ends while a concept-create mutation it started is still in flight, so a success toast from one test can never be counted by the next.
- [ ] The criterion-4 test ("a successful add shows a success toast, closes the dialog and invalidates the queries") checks that its own POST was sent before it checks the toast.
- [ ] `no-stubs.test.ts` scans only regular files under `frontend/src`, so a directory whose name ends in `.ts`, `.js` or `.svelte` (such as the `__screenshots__/add-concept-dialog.svelte.test.ts/` directory Vitest writes when a browser test fails) does not make it throw `EISDIR`.
- [ ] The stubs scan still reports an import of `features/ontology/stubs` from any source file, as it does today.
- [ ] Frontend tests cover each criterion above, and the add-concept-dialog suite passes 10 runs in a row.

## Out of scope
- Changing `AddConceptDialog` or other production frontend code.
- Changing Vitest's screenshot settings or any other test configuration.
