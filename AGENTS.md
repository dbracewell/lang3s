# Lang3s agent guide

Lang3s is a Python library for NLP and text analytics, plus a Svelte web app. The app lets people visualize, slice and dice their extractions, and eventually chat with them. CLAUDE.md is a symlink to this file.

The delivery process is in PROCESS.md. Read it before starting a story.

Stories are implemented interactively through `/tdd <story-id>` (`.claude/commands/tdd.md`):
- **Orchestrator (Claude Code):** drives the 5-phase workflow (`Intake -> Red -> Green -> agy Handoff Review -> Refactor & Finalize`) with human `[CHECKPOINT]` pauses.
- **Claude Code sub-agents (`.claude/agents/`):** `test-writer` (Red phase, test files only) and `implementer` (Green & Refactor phases, production code only), both using Claude Opus.
- **Independent review (`agy`, Gemini 4 Neon):** human-triggered in Phase 4 via `scripts/review.sh`, reading `.tdd/review-request.md` and writing `.tdd/review-feedback.md`.

## Rules for every agent
- Work only on the story branch (`story/<id>`, branched from `main`). Never commit to or merge into `main`.
- Never merge, approve, or force-push. Humans make those decisions through pull requests.
- Never set `status`, `approved_by`, or `approved_hash` in a story, and never edit a story once it is approved (do not tick acceptance criteria checkboxes). Only a human runs `scripts/approve-story.sh` and `scripts/finish-story.sh`.
- Stories live in `backlog/` (copy `backlog/TEMPLATE.md`).
- Tests live next to the code they cover:
  - backend: `backend/packages/<pkg>/tests/`
  - frontend: `*.test.ts`, `*.spec.ts`, and `*.e2e.ts` files under `frontend/`
  
  The `test-writer` may change only these files. The `implementer` must not change them.
- Never edit test files to make them pass. If a test is wrong, say so.
- Follow the test hygiene rules in `PROCESS.md`. Automated tests are required for behavioral and code changes, and agents may skip Phase 2 (Red) when no automated tests are needed and the human approves at the Phase 1 checkpoint.
- Never change a gate (`scripts/`, `.importlinter`, `tach.toml`, `.dependency-cruiser.cjs`, `stryker.config.mjs`, or lint and type config) to get past a failure.
- Follow the existing patterns in the codebase before you introduce new ones.
- Triage gaps and review findings as fix now (matters for this story), follow-up story (matters, but outside this story), or drop (nice-to-have). Propose follow-up stories only when they are meaningful. See "Triaging gaps and review findings" in PROCESS.md.

## Repo layout
```
backend/            uv workspace, Python 3.12 (packages/*)
  packages/core     config, logging, exceptions, normalizers, retries, Redis, parallel runners, file readers
  packages/ml       PyTorch layers (LoRA/DoRA adapters, local attention), losses, math
  packages/nlp      Document/TextAnnotation schema, ontology, spaCy pipeline, GLiNER NER, coref, events, heavy tagger
  packages/services FastAPI app (lang3s.services.apps.main), Postgres + pgvector via async SQLAlchemy
  packages/training training scripts for event frames and heavy-tagger heads
  packages/repo     test-only: repo tooling tests (CI workflow, root package.json), no src/
frontend/           SvelteKit app (@lang3s/frontend)
backlog/ scripts/   story workflow (see PROCESS.md)
```
Each side has its own README: [backend/README.md](backend/README.md) and [frontend/README.md](frontend/README.md).
Dependency direction: `core` ← `ml` ← `nlp` ← `services`. Lower packages must never import from higher ones. Every package is a namespace package under `src/lang3s/<pkg>/`.

## Commands
Run everything from the repo root. The root `package.json` uses pnpm workspaces.

| Task | Command |
| --- | --- |
| Run both apps (mprocs) | `pnpm dev` |
| All tests (test gate) | `pnpm test` (backend pytest, then frontend Vitest and Playwright) |
| All lint and import boundaries (lint gate) | `pnpm run lint` (ruff, Prettier, ESLint, then `check-deps`) |
| All typechecks (typecheck gate) | `pnpm run typecheck` (backend basedpyright, then frontend svelte-check) |
| Import boundaries and declared deps | `pnpm run check-deps` (import-linter and tach for the backend, dependency-cruiser for the frontend) |
| Mutation testing (mutation gate) | `pnpm run mutate` (`scripts/mutate.sh`, Stryker on frontend files changed since `main`) |
| Backend install | `pnpm uv sync --all-packages` |
| Backend tests for one package | `pnpm uv run pytest packages/<pkg>` |
| Backend types | `pnpm --filter @lang3s/backend typecheck` |
| Add a backend dependency | `pnpm uv add --package lang3s-<pkg> <dep>` |
| Download NLP models | `pnpm uv run python -m lang3s.nlp download` |
| Frontend unit tests only | `pnpm --filter @lang3s/frontend test:unit --run` |
| Frontend types | `pnpm --filter @lang3s/frontend check` |
| Regenerate API client | `pnpm --filter @lang3s/frontend codegen` (needs the backend running on :23000) |

Deterministic quality gates — all must exit `0` before opening a pull request: `pnpm test`, `pnpm run lint`, `pnpm run typecheck` (`pnpm --filter @lang3s/backend typecheck` and `pnpm --filter @lang3s/frontend check`), and `pnpm run mutate` (`scripts/mutate.sh`, when frontend source files change).

## Backend conventions
- Use ruff (line length 120, rules E, F, I) and basedpyright in standard mode. Don't import another module's private names.
- Each service domain lives in `services/domain/<name>/` and has `models.py` (SQLAlchemy), `schemas.py` (Pydantic v2), `repository.py` (takes an `AsyncSession`), and `router.py` (`APIRouter`).
- Routes inject the repository through an `Annotated[..., Depends(...)]` alias, set a camelCase `operation_id`, and check `user.has_permission(Permissions.<area>.<action>)` before they act.
- Raise the coded exceptions from `services/common/exceptions.py` (for example `NotFoundException` or `ForbiddenException`), never a bare `HTTPException`. Clients get an `ErrorDetail`, never an internal error message.
- Write Postgres queries with the SQLAlchemy expression API and DuckDB analytics queries with the Ibis expression API (`services/domain/analytics/`). Never format SQL strings.
- Settings come from `lang3s.core.config` (pydantic-settings, environment variables, Docker secrets). Don't read `os.environ` directly.
- Respect the import layering in `backend/.importlinter`. Declare every third-party import in the importing package's own `pyproject.toml`, even when another package already pulls it in transitively. `tach check-external` fails otherwise.
- A package whose modules import only the standard library, pydantic, and other lightweight `lang3s` modules names its modules with a leading underscore (for example `_job.py`) and re-exports its public names from `__init__.py` with `__all__`. Code outside a package imports from the package (`from lang3s.core.schema import Job`), never from one of its `_` modules. Outside the package, only tests in the same backend package may import a `_` module directly. This applies to new packages and to existing packages when they are next refactored. No mass rename is required.
- An `__init__.py` must not re-export modules that load heavy dependencies (for example torch, numpy, scikit-learn, umap, spaCy, GLiNER, transformers, or pydantic-ai) that its other exported names do not need. Such a package keeps public module names, and callers import from the module, so importing one name never loads a library it does not use.
- Tests use pytest. Mock heavy models and the database. Unit tests must not download models or need a GPU.

## Frontend conventions
- Use Svelte 5 runes only, with experimental async and remote functions turned on. Server data access goes in `*.remote.ts` files (`query`, `form`, `command`).
- Import with `#lib/...` and include the file extension (`#lib/features/auth/schemas.ts`).
- Organize features under `src/lib/features/<name>/` with `components/`, `schemas.ts` (zod), and an `index.ts` barrel.
- A feature may import only itself, `common`, and `auth`. Client code must never import `src/lib/server`. Both rules are enforced in `frontend/.dependency-cruiser.cjs`.
- `src/lib/clients/core/` is generated by hey-api and `src/lib/components/ui/` comes from shadcn-svelte. Don't hand-edit either one: regenerate the client, or customize UI by composition.
- Call the backend through the generated `ApiClient` and TanStack Query hooks (`src/lib/api.ts` attaches the better-auth JWT).
- Formatting is Prettier with tabs (width 4), one attribute per line, and Tailwind class sorting.
- Test file names: `*.test.ts` (node), `*.svelte.test.ts` (browser component), `*.e2e.ts` (Playwright).
- Before Svelte, shadcn-svelte, or better-auth work, read the matching skill in `frontend/.agents/skills/`.

## Auth and security
- better-auth in the frontend (SQLite, `AUTH_DATABASE_URL`) owns users, roles, and sessions, and it issues JWTs. The backend verifies those JWTs against the frontend's JWKS (`services/common/security.py`). Permissions are checked on both sides.
- No secrets in code or config. The required environment variables are listed in `mprocs.yaml` and the repo-root `.env.example`.
- Validate all input at trust boundaries: zod on the frontend, Pydantic on the backend.
- Treat document text as untrusted. Escape or sanitize it before rendering (`features/common/sanitizers.ts`). Never use `{@html}` on raw content.
- Return generic error messages to clients.
