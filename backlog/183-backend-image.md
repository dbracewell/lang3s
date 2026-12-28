status: approved
approved_by: David Bracewell
approved_hash: ba9e04b48c219dca3245c8ce57189b4b9d18ddee2ec8abb2d4687bedf85f9d84

# 183-backend-image Backend image
Depends on: 178-cpu-torch-lock, 179-db-prepare-command

## User story
As an operator, I want one backend image so that the API, the annotation worker and the migrate step always run the same version.

## Context
Model files come from the filestore volume (186-models-image). spaCy models are Python packages, so they belong in this image. The Hugging Face cache must point at the volume.

## Acceptance criteria
- [ ] One Dockerfile builds for linux/amd64 and linux/arm64 from the locked dependencies.
- [ ] The same image runs the API, the annotation worker and `python -m lang3s.services.db prepare`, chosen by command.
- [ ] The processes run as a non-root user and write only to the filestore volume and temporary directories.
- [ ] The English, Spanish and Japanese spaCy models are installed. A document in each language is annotated with no network access.
- [ ] The image contains no CUDA packages, development dependencies, tests, `.env` files or secrets.
- [ ] The API has a health endpoint that needs no sign-in. It returns 200 when Postgres and Redis respond and 503 otherwise, and does not say why in the response.
- [ ] On `SIGTERM`, the API and the worker exit within 30 seconds.
- [ ] The number of annotation workers is configurable and defaults to 1.
- [ ] The image sets `USE_HUB_KERNELS=NO`, so `transformers` cannot download compute code from Hugging Face while Lang3s runs.

## Out of scope
- GPU support.
- Splitting the topic worker out of the API.
