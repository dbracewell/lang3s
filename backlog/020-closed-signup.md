status: approved
approved_by: David Bracewell
approved_hash: f44757e3f3f02711c49117aefc2cd4a5e9c7ec67305d3f52f51e592d4c4be396

# 020-closed-signup Only admins can create accounts, and install always creates the admin
Depends on: none

## User story
As a Lang3s operator, I want accounts to be created only by an admin or by the one-time install so that nobody on the network can register themselves and read the shared documents.

## Acceptance criteria
- [ ] `POST /api/auth/sign-up/email` with a valid name, email and password returns a 4xx response and creates no row in the `user` table, both before and after install.
- [ ] On a fresh database, `/install` with the correct passphrase creates exactly one user with role `admin` in one step (`auth.api.createUser` with `role: "admin"`, not sign-up followed by an `UPDATE`), and that user can then log in.
- [ ] If `/install` fails after the passphrase check, no user row remains, so `hasUsers()` is still false and install can be retried.
- [ ] `/install` with a wrong passphrase creates no user and returns the existing passphrase field error.
- [ ] An admin can still create users from the admin Users page, and those users can log in.
- [ ] A frontend test covers each criterion above against the real better-auth configuration in `src/lib/server/auth.ts` with a throwaway SQLite database.

## Out of scope
- Invitations, email verification or password-reset flows.
- Rate limiting install or login (see 025-auth-rate-limits).
- Changing roles or permissions.
