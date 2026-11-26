status: approved
approved_by: David Bracewell
approved_hash: ca7e1adf2d281f5448b9f2052c6ef6334726810f2183ad2b42858ffce198cec4

# 025-auth-rate-limits Login, install and API-key verification are rate limited
Depends on: none

## User story
As a Lang3s operator, I want repeated login, install and API-key verification attempts to be slowed down so that passwords, the admin passphrase and API keys can't be brute-forced.

## Acceptance criteria
- [ ] After 5 failed logins for the same email or client IP within 1 minute, the login remote function refuses further attempts for that key with a generic "Too many attempts, try again later" error until the window passes, even with the correct password.
- [ ] After 5 failed `/install` passphrase attempts from one client IP within 1 minute, further attempts are refused the same way.
- [ ] `/api/verify` returns 429 after 100 requests from one client IP within 1 minute.
- [ ] A successful login is not counted toward the limit.
- [ ] Limits apply to the server-side `auth.api.signInEmail` path used by `auth.remote.ts`, not only to better-auth's HTTP handler.
- [ ] Frontend tests cover each criterion above using a fake clock.

## Out of scope
- Account lockout, CAPTCHA or notifying users of failed attempts.
- Shared rate-limit storage across several frontend instances.
