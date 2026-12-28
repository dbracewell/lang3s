status: approved
approved_by: David Bracewell
approved_hash: d2060a99c404253b2e4d5c66ef44f952b14e6c17f32ea30188b597dd3f71e228

# 184-frontend-image Frontend image
Depends on: 180-frontend-node-server, 181-multi-host-auth

## User story
As an operator, I want a frontend image that is configured when it starts so that one published image works for every install.

## Context
In `node:24-slim`, `pnpm install --prod` fails while installing `better-sqlite3`: it runs `node-gyp rebuild`, and the image has no build tools. The package still loaded and worked there afterwards (seen in story 180 on arm64), so the image build needs either build tools in an earlier stage or a way to skip that step.

## Acceptance criteria
- [ ] One Dockerfile builds for linux/amd64 and linux/arm64 from the frontend lockfile, and `better-sqlite3` loads on both.
- [ ] The same image runs with different allowed origins, backend URL and Redis host set at start, without a rebuild.
- [ ] The process runs as a non-root user, and the auth database is on a volume. Users are still there after the container is replaced.
- [ ] The image contains no development dependencies, tests, `.env` files, local databases or secrets, and its build needs no real secret.
- [ ] A health check reports healthy once the server responds, whether or not the first admin exists.

## Out of scope
- Serving static files from a CDN.
- HTTPS inside this container.
