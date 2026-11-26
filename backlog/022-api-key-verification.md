status: approved
approved_by: David Bracewell
approved_hash: 241a4bf209115e2fd01863b59a85830b945aba849e17e497be0eb5bb493f94a1

# 022-api-key-verification Revoked API keys stop working quickly and the client never prints keys
Depends on: none

## User story
As a Lang3s admin, I want a revoked API key to stop working within a minute, a valid key to keep working through a short auth-server outage, and the Python client to never print a key, so that key revocation is trustworthy and keys don't leak into logs.

## Acceptance criteria
- [ ] The backend caches a successful API-key check (`_check_api_key` in `services/common/security.py`) for at most 60 seconds. A test that revokes a key and advances time past the TTL gets a 401.
- [ ] A failed check (auth server error, timeout, connection error, or `valid: false`) is never cached: a services test where the first call fails and the second succeeds returns the user on the second call.
- [ ] The request to `{auth_url}/api/verify` uses a timeout of at most 5 seconds. A test with a hanging auth server gets a 401 within that time.
- [ ] `lang3s.client` never writes an API key to stdout, stderr or logs. A client test runs `list_jobs` and `annotate` with a known key and asserts it appears in none of them.
- [ ] Every `requests` call in `lang3s.client` passes a timeout.

## Out of scope
- Changing how the frontend issues or stores API keys.
- Rate limiting `/api/verify` (see 025-auth-rate-limits).
