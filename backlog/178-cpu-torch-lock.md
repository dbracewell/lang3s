status: approved
approved_by: David Bracewell
approved_hash: 3a2b236ac03202c2a4deb0b1e540171314d786f7f6463d563a0c63cc2b863cf8

# 178-cpu-torch-lock CPU-only PyTorch on Linux
Depends on: none

## User story
As someone running Lang3s on a CPU, I want the backend to install without CUDA so that images are smaller and faster to download.

## Context
On Linux, `backend/uv.lock` resolves `torch` to the PyPI build, which depends on the CUDA packages. PyTorch publishes CPU builds on its own index. `backend/pyproject.toml` also declares an unused `pytorch-cu121` index and `torch-dev` source.

## Acceptance criteria
- [ ] On Linux amd64 and arm64, `uv sync --all-packages --locked` installs a CPU build of `torch` and no package whose name starts with `nvidia-` or `cuda-`.
- [ ] On macOS, `torch` still installs, and `torch.backends.mps.is_available()` returns the same value as before the change.
- [ ] The unused `pytorch-cu121` index and `torch-dev` source are removed.
- [ ] `pnpm test`, `pnpm run lint` and `pnpm run typecheck` exit 0 with the new lockfile.
- [ ] The backend README says how a developer with an NVIDIA GPU installs a CUDA build locally.

## Out of scope
- Publishing a GPU image.
- Upgrading `torch` or other packages beyond what the source change needs.
