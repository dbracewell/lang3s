# Lang3s agent guide

Lang3s is a Python library for NLP and text analytics, plus a Svelte web app. The app lets people visualize, slice and dice their extractions, and eventually chat with them. CLAUDE.md is a symlink to this file.

The delivery process is in PROCESS.md. Read it before starting a story.

Story roles are split by tool. `scripts/run-story.sh` runs them, configured in `workflow.env`:
- **Claude Code writes code:** `test-writer` and `implementer`, defined in `.claude/agents/`.
- **Antigravity (`agy`, Gemini 4 Neon) reviews:** `story-validator`, `story-reviewer`, and `security-reviewer`, defined in `.agents/agents/`. Reviewers never edit files. They return JSON matching `scripts/review-verdict.schema.json`, and the driver writes it to `reviews/`.

## Rules for every agent
- Work only on the story branch the driver creates (`story/<id>`). Never commit to or merge into `main`.
- Never merge, approve, or force-push. Humans make those decisions through pull requests.
- Never set `status`, `approved_by`, or `approved_hash` in a story, and never edit a story once it is approved. Only a human runs `scripts/approve-story.sh` and `scripts/finish-story.sh`.
- Stories live in `backlog/` (copy `backlog/TEMPLATE.md`). Handoff notes go in `handoff/`. Reviewer verdicts go in `reviews/`.
- Tests live next to the code they cover (`TEST_PATHS` in `workflow.env`):
  - backend: `backend/packages/<pkg>/tests/`
  - frontend: `*.test.ts`, `*.spec.ts`, and `*.e2e.ts` files under `frontend/`
  
  The test-writer may change only these files. The implementer must not change them.
- Never edit test files to make them pass. If a test is wrong, say so in the handoff note.
- Never change a gate (`workflow.env`, `scripts/`, lint or type config) to get past a failure.
- Follow the existing patterns in the codebase before you introduce new ones.

## Repo layout
```
backend/            uv workspace, Python 3.12 (packages/*)
  packages/core     config, logging, exceptions, normalizers, retries, Redis, parallel runners, file readers
  packages/ml       PyTorch layers (LoRA/DoRA adapters, local attention), losses, math
  packages/nlp      Document/TextAnnotation schema, ontology, spaCy pipeline, GLiNER NER, coref, events, heavy tagger
  packages/services FastAPI app (lang3s.services.main), Postgres + pgvector via async SQLAlchemy
  packages/training training scripts for event frames and heavy-tagger heads
  packages/repo     test-only: repo tooling tests (CI workflow, root package.json), no src/
frontend/           SvelteKit app (@lang3s/frontend)
backlog/ handoff/ reviews/ scripts/   story workflow (see PROCESS.md)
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
| Import boundaries and declared deps | `pnpm run check-deps` (import-linter and tach for the backend, dependency-cruiser for the frontend) |
| Mutation testing (mutation gate) | `pnpm run mutate` (Stryker on frontend files changed since `main`) |
| Backend install | `pnpm uv sync --all-packages` |
| Backend tests for one package | `pnpm uv run pytest packages/<pkg>` |
| Backend types | `pnpm --filter @lang3s/backend typecheck` |
| Add a backend dependency | `pnpm uv add --package lang3s-<pkg> <dep>` |
| Download NLP models | `pnpm uv run python -m lang3s.nlp download` |
| Frontend unit tests only | `pnpm --filter @lang3s/frontend test:unit --run` |
| Frontend types | `pnpm --filter @lang3s/frontend check` |
| Regenerate API client | `pnpm --filter @lang3s/frontend codegen` (needs the backend running on :23000) |

The driver's gate commands (`TEST_CMD`, `LINT_CMD`, `MUTATE_CMD`) are set in `workflow.env`. Agents run through the driver may use `git`, `pnpm`, `uv`, `npm`, and `npx`.

## Backend conventions
- Use ruff (line length 120, rules E, F, I) and basedpyright in standard mode. Don't import another module's private names.
- Each service domain lives in `services/domain/<name>/` and has `models.py` (SQLAlchemy), `schemas.py` (Pydantic v2), `repository.py` (takes an `AsyncSession`), and `router.py` (`APIRouter`).
- Routes inject the repository through an `Annotated[..., Depends(...)]` alias, set a camelCase `operation_id`, and check `user.has_permission(Permissions.<area>.<action>)` before they act.
- Raise the coded exceptions from `services/common/exceptions.py` (for example `NotFoundException` or `ForbiddenException`), never a bare `HTTPException`. Clients get an `ErrorDetail`, never an internal error message.
- Write queries with the SQLAlchemy expression API. Never format SQL strings.
- Settings come from `lang3s.core.config` (pydantic-settings, environment variables, Docker secrets). Don't read `os.environ` directly.
- Respect the import layering in `backend/.importlinter`. Declare every third-party import in the importing package's own `pyproject.toml`, even when another package already pulls it in transitively. `tach check-external` fails otherwise.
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
- No secrets in code or config. The required environment variables are listed in `mprocs.yaml` and `frontend/.env.example`.
- Validate all input at trust boundaries: zod on the frontend, Pydantic on the backend.
- Treat document text as untrusted. Escape or sanitize it before rendering (`features/common/sanitizers.ts`). Never use `{@html}` on raw content.
- Return generic error messages to clients.
