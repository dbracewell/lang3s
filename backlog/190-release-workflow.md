status: approved
approved_by: David Bracewell
approved_hash: 41b9c6b0c5a20d060f5632ecc70df80b25a6d0ed5edf7519221c0acd38d34dcf

# 190-release-workflow Publish a release from a tag
Depends on: 188-image-ci, 189-public-repo-readiness

## User story
As the maintainer, I want a version tag to publish the images and a GitHub Release so that users always have a checked version to install.

## Context
The Asterism project has a working release workflow for amd64 and arm64 on GHCR, with checks before publishing. Follow its approach.

## Acceptance criteria
- [ ] Pushing a tag such as `v1.2.0` publishes the backend, frontend and Postgres images for amd64 and arm64 under that version. The run fails before building if the tag differs from the version in the root `package.json`.
- [ ] Version tags and `latest` are added only after both architectures pass the smoke test and a scan finds no critical vulnerability that has a fix.
- [ ] A pre-release tag such as `v1.2.0-rc.1` does not move `latest` and is marked as a pre-release.
- [ ] The run fails if the models version named in the Compose file is not published.
- [ ] The GitHub Release holds release notes, `install.sh`, the Compose and proxy files, and a checksum file. The Compose file names exact image versions.
- [ ] Each published image has a build provenance attestation that `gh attestation verify` accepts.
- [ ] Running the workflow by hand rehearses all steps up to publishing, and publishes no tag or release.
- [ ] Only the publishing jobs can write packages or releases, and no long-lived token is used.
- [ ] The repository address in `install.sh` and the release files comes from the repository running the workflow, so a rename needs no code change.

## Out of scope
- A GPU image.
- Building the models image in CI.
- Choosing version numbers or writing release notes automatically.
