status: draft
approved_by:
approved_hash:

# 023-api-key-auth-coded-401 Rejected credentials return a coded 401 and API keys skip the JWT fallback
Depends on: 022-api-key-verification

## User story
As a Lang3s API client, I want a rejected API key or token to return the same coded 401 `ErrorDetail` as every other error, and an invalid API key to be rejected without being tried as a JWT, so that auth failures are consistent and predictable.

## Acceptance criteria
- [ ] `require_auth` in `services/common/security.py` raises `UnauthorizedException` instead of a bare `HTTPException`, for a missing credential, a rejected API key, and an invalid JWT. A services test checks each case returns 401 with the `ErrorDetail` body the other coded exceptions produce.
- [ ] A bearer credential starting with `lang3s-api-key-` that fails the API-key check gets a 401 without `verify_jwks_token` being called. A test asserts it is never called.
- [ ] A valid JWT still authenticates, and a valid API key still returns its user. Existing route tests pass unchanged.
- [ ] The 401 body never includes the submitted credential or an internal error message. A test checks the response body for the submitted key and token.

## Out of scope
- API-key caching, timeouts and redirect handling (done in 022-api-key-verification).
- Changing how the frontend issues or stores API keys.
- Rate limiting `/api/verify`.
