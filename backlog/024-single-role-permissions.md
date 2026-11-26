status: approved
approved_by: David Bracewell
approved_hash: a02c6dbdcea7e2bf3450ffc55d388c20eb1a6b1b25a9c378547074ed9d54b869

# 024-single-role-permissions The UI and the backend agree on what each role can do
Depends on: none

## User story
As a Lang3s user, I want the actions the UI shows me to be exactly the actions the backend lets me do, so that I never see a button that always fails with 403 and never miss one I'm allowed to use.

## Acceptance criteria
- [ ] One definition of role permissions exists. `RolePermissions` in `lib/server/role-permissions.ts` is derived from the better-auth role statements in `features/auth/permissions.ts` (or the reverse), not maintained by hand alongside them.
- [ ] Permission names match between the UI and the JWT (for example, there is no separate `jobs:view` and `job:list`).
- [ ] A `dataLoader` either has `metadata:edit` and `ontology:edit` in both the UI and the JWT `permissions` claim, or in neither. The chosen behavior is stated in the pull request.
- [ ] A frontend test asserts, for every role, that the permissions `roleHasPermissions` grants equal the permissions `getPermissionsForRole` puts in the JWT.
- [ ] A frontend test asserts that every permission the backend checks (every `Permissions.*` action in `services/common`) exists in the frontend definition.

## Out of scope
- Adding new roles or permissions.
- Per-document or per-project access control (documents are shared with all accounts).
