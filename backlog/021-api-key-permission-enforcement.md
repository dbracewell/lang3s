status: approved
approved_by: David Bracewell
approved_hash: 130aba0733e7278ed29920010983867d042c79f737bd9e8fea31821b5bb18926

# 021-api-key-permission-enforcement Users without API-key permissions can't create or delete keys through any route
Depends on: none

## User story
As a Lang3s admin, I want the `apiKey:create` and `apiKey:delete` permissions enforced on every route that creates or deletes an API key so that a `user` or `analyst` can't mint a key by calling better-auth's own endpoints.

## Acceptance criteria
- [ ] A signed-in `user` or `analyst` who calls `POST /api/auth/api-key/create` directly gets a 403 response and no key is stored.
- [ ] A signed-in `user` or `analyst` who calls `POST /api/auth/api-key/delete` directly for a key gets a 403 response and the key still exists.
- [ ] Any other api-key plugin route that creates, updates or deletes keys is also refused for roles without the matching permission.
- [ ] `modeller`, `dataLoader` and `admin` users can still create, list and delete their own keys through the profile page.
- [ ] Enforcement lives in one server-side place (a better-auth `hooks.before` middleware or the SvelteKit server hook) that reads the same role permissions as `requirePermission` in `auth.remote.ts`.
- [ ] Frontend tests cover each case above by calling the HTTP endpoints, not only the remote functions.

## Out of scope
- Changing which roles hold which permissions (see 024-single-role-permissions).
- API-key verification on the backend (see 022-api-key-verification).
