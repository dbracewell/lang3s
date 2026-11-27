status: approved
approved_by: David Bracewell
approved_hash: da50413ddd4a491bf9ba6b84be04b41b6c4985fe9fb22622050e12dae4268516

# 026-generic-client-errors Users see generic error messages, never internal error text
Depends on: none

## User story
As a Lang3s operator, I want users to see generic, fixed error messages so that internal details and whether an email is registered never reach the browser.

## Acceptance criteria
- [ ] In production builds, `handleError` in `hooks.client.ts` returns a fixed generic message, never `error.message`, matching `hooks.server.ts`. Dev builds may still show the message.
- [ ] Remote functions in `features/auth/auth.remote.ts` never pass a better-auth `APIError.message` to `invalid()`. Each maps known error codes to fixed messages and falls back to a generic one.
- [ ] Creating a user with an email that already exists and creating one with an email that doesn't exist but fails for another reason show messages that don't reveal which case occurred.
- [ ] `routes/(main)/profile/+page.svelte` and `routes/(main)/admin/users/+page.svelte` never render `err.message` in toasts or form errors.
- [ ] The backend's `RequestValidationError` handler returns `detail` as a plain string, not a JSON-encoded string inside a string.
- [ ] Frontend and services tests cover each criterion above, including a thrown error whose message contains a secret-looking string that must not appear in the output.

## Out of scope
- Translating messages into other languages.
- Changing `ErrorDetail` or the coded backend exceptions.
