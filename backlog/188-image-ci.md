status: approved
approved_by: David Bracewell
approved_hash: f2b804159e9114adcefb0558823109b417fa6d50ecb994664a2206cc2f188e7c

# 188-image-ci Check the images on pull requests
Depends on: 187-compose-stack

## User story
As a maintainer, I want pull requests to build and start the images so that a broken container is found before a release.

## Acceptance criteria
- [ ] A pull request that changes `backend/`, `frontend/`, `docker/`, a lockfile or the workflow builds the backend, frontend and Postgres images. Other pull requests skip the work and still report success.
- [ ] The job starts the stack and checks that the migrate step succeeds, the health checks pass, an admin can be created, and a signed-in API request returns 200.
- [ ] The job runs without the models image, and annotation is not checked. The workflow says so in its summary.
- [ ] A second run prepares a database created at an older schema revision and checks that its rows are kept.
- [ ] The job fails if an image runs as root, contains a CUDA package or contains a `.env` file.
- [ ] When a check fails, the service logs are shown in the job output with no secret values.
- [ ] The job has read-only permissions and publishes nothing.

## Out of scope
- Testing arm64 on pull requests. The release workflow does that.
- Changing the existing lint, typecheck and test jobs.
