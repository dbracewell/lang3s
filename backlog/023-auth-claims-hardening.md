status: approved
approved_by: David Bracewell
approved_hash: 59ee9353b4d5da8a9ecad301e2a403133d94caa042d885065af8cefd265b15ec

# 023-auth-claims-hardening The backend rejects tokens without an expiry and never 500s on missing claims

Depends on: none

## User story

As a Lang3s admin, I want the backend to reject tokens that never expire, to treat missing permission claims as "no permissions", and to keep the system key out of any user object, so that a malformed token can't grant lasting access or crash the API.

## Acceptance criteria

- [ ] A correctly signed RS256 JWT with valid `aud` and `iss` but no `exp` claim gets a 401 response.
- [ ] A valid JWT or API-key verify response with no `permissions` claim authenticates as a user with no permissions. A permission-checked route then returns 403, not 500.
- [ ] `require_auth` raises the coded `UnauthorizedException` from `services/common/exceptions.py`, not `HTTPException`, and the 401 body is an `ErrorDetail`.
- [ ] `SYSTEM_USER` is removed from `security.py`, and no `AuthedUser` ever holds `config.system_key`.
- [ ] `config.system_key` is a `SecretStr`, and `repr(config)` does not contain its value. Every existing use calls `get_secret_value()`.
- [ ] Services and core tests cover each criterion above.

## Out of scope

- Changing the JWT algorithm, audience or issuer checks, which are already correct.
- JWKS caching behavior.
