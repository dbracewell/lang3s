status: approved
approved_by: David Bracewell
approved_hash: e5fac3f240aa582f6fb22eae3a2efef167aeab2c26febcc0726736c7113a4f0b

# 181-multi-host-auth Sign in from localhost, a LAN address or a domain
Depends on: 180-frontend-node-server

## User story
As a user, I want to sign in at whichever address reaches my Lang3s install so that the same install works on this machine, on my network and on a domain.

## Context
better-auth and the `/api/stream` headers use the single `ORIGIN`. JWTs are issued for that address, while the backend checks issuer and audience against `AUTH_URL`, which in containers is an internal address. better-auth can resolve its base URL per request from a list of allowed hosts.

## Acceptance criteria
- [ ] A setting lists the allowed origins. With `http://localhost`, `http://192.168.1.20` and `https://lang3s.example.com` listed, sign-in, sign-out and form submissions work on each one.
- [ ] A sign-in or form submission from an origin that is not listed is refused, and no session cookie is set.
- [ ] Session cookies are `Secure` on an HTTPS origin, and are not on a plain HTTP origin, where they would otherwise be dropped.
- [ ] JWTs carry one fixed issuer and audience whichever origin the user signed in on. The backend checks them against its own setting, separate from `AUTH_URL`, and still fetches keys from `AUTH_URL`.
- [ ] A JWT with another issuer or audience gets a 401.
- [ ] The scheme and host are taken from proxy headers only when the install is configured as being behind a proxy. Otherwise a client that sends those headers changes nothing.
- [ ] API calls and live updates work when the browser reaches the API at `/api/py` on the page's own origin.
- [ ] With only `ORIGIN` and `AUTH_URL` set, as in `.env.example`, development works as before.

## Out of scope
- Sharing one session between two addresses.
- Single sign-on.
- Proxy and certificate setup (187-compose-stack).
