# Lang3s backend

The Python side of Lang3s: an NLP and text-analytics library and the FastAPI service the frontend talks to. It's a [uv](https://docs.astral.sh/uv/) workspace of five packages that share the `lang3s` namespace.

| Package | Import | What it does |
| --- | --- | --- |
| [`lang3s-core`](packages/core/README.md) | `lang3s.core` | Settings, logging, coded exceptions, text and URL normalizers, retries, Redis clients, thread, process, and async runners, file readers |
| [`lang3s-ml`](packages/ml/README.md) | `lang3s.ml` | PyTorch building blocks: LoRA/DoRA adapters, local window attention, focal and BIO transition losses, vector math, LLM agent helpers |
| [`lang3s-nlp`](packages/nlp/README.md) | `lang3s.nlp` | `Document` and annotation schema, ontology, spaCy preprocessing, GLiNER NER, coreference, event frames, multitask tagger, pipeline builder |
| `lang3s-services` | `lang3s.services` | FastAPI app over Postgres + pgvector: documents, ontology, metadata, search, topics |
| `lang3s-training` | `lang3s.training` | Scripts that build event frames and verb ontologies and train tagger heads |

Packages may only import downward:

```
services ─┐
          ├─▶ nlp ─▶ ml ─▶ core
training ─┘
```

`pnpm --filter @lang3s/backend check-deps` enforces this.

## Requirements

- Python 3.12 (uv installs it from `.python-version`)
- uv
- PostgreSQL with the `pgvector`, `pgroonga`, and `ltree` extensions, for the services package. The [Postgres image](#postgres-image) has all three
- Redis, for topic-model jobs and the queue-backed parallel runners

## Setup

From the repo root:

```bash
pnpm uv sync --all-packages              # install every package and the dev tools
pnpm uv run python -m lang3s.nlp download  # spaCy models and the default GLiNER checkpoint
cp .env.example .env                     # one .env for both apps; set DATABASE_URL and AUTH_URL
```

Run `python -m lang3s.nlp download --help` for language and model options.

### Using an NVIDIA GPU on Linux

On Linux, `uv.lock` installs the CPU build of `torch`, without the CUDA packages. To use a GPU locally, replace it with the CUDA build of the same version after the sync above:

```bash
pnpm uv pip install --torch-backend cu132 "torch==2.15.0+cu132"
export UV_NO_SYNC=1                      # keep uv run from restoring the CPU build
```

This installs from `https://download.pytorch.org/whl/cu132`. Keep the `+cu132` suffix: without it, uv treats the installed CPU build as a match and changes nothing. If `uv.lock` has a newer `torch`, use that version instead.

`uv run` syncs the environment with the lockfile, and so do the `pnpm` scripts that call it, such as `pnpm dev`. Set `UV_NO_SYNC=1` in every shell you use, or pass `--no-sync` to a single `uv run`. After a `pnpm uv sync`, install the CUDA build again.

Then set `NER_INFERENCE_DEVICE`, `TAGGER_INFERENCE_DEVICE`, and `EMBEDDER_INFERENCE_DEVICE` to `cuda` in `.env`. To train models on the GPU (`event-trigger-train` in `lang3s.training`), set `TRAINING_DEVICE` too. They all default to `cpu`.

## Creating the database

```bash
pnpm db:push                             # from the repo root
pnpm db:seed                             # load only the ontology
```

`pnpm db:push` builds both databases from the current models. It first runs `python -m lang3s.services.db push` against `DATABASE_URL`, then the frontend's `auth:migrate` for the better-auth tables, and stops at the first failure.

The backend step runs in one transaction. It creates the `vector`, `pgroonga`, and `ltree` extensions, then every table that doesn't exist yet, then the ten hash partitions of `text_annotations`, and finally loads the default entity and verb ontology into the `ontology` tables. If anything fails, nothing is created.

`pgroonga` must be installed on the Postgres server before you run it, and creating it usually needs a superuser.

It's meant for new or development databases. It only creates what is missing: it doesn't migrate changed tables, and it never drops anything. At the end it stamps the database at the Alembic head, so a `db:update` straight after `db:push` applies nothing.

`pnpm db:seed` runs only the ontology load (`python -m lang3s.services.db seed-ontology`). Nodes are matched by name. It adds missing nodes and missing mappings, and never changes or overwrites existing rows, so edits made through the API survive a re-run. It doesn't remove rows that are no longer in the JSON files.

## Migrating the database

```bash
pnpm db:update                           # from the repo root: migrate existing databases
pnpm db:revision -m "add widgets"        # generate a backend migration from model changes
```

Use `db:push` for new or development databases. Use `pnpm db:update` for existing databases that must keep their data: it runs `alembic upgrade head` (config in `packages/services/alembic.ini`) against `DATABASE_URL`, then the frontend's `auth:migrate`, and stops at the first failure.

The first migration is a baseline that builds the same schema as `db:push`. It doesn't load the ontology.

A database built by an older `db:push`, from before the migrations existed, isn't stamped, so `db:revision` fails with "Target database is not up to date". Run `pnpm db:update` once to stamp it at the head. The baseline only creates what is missing, so it keeps your data.

`python -m lang3s.services.db prepare` brings the backend database at `DATABASE_URL` up to date whatever its state, so it is safe to run on every start:

- An empty database is created and stamped, as with `db:push`.
- A stamped database gets the migrations it is missing, one at a time. If one fails, the migrations before it are kept and the next run continues from there. At the head, nothing changes, and deleted ontology entries stay deleted.
- A database with Lang3s tables but no Alembic revision is refused: stamp it by hand first. So is a database at a revision this version doesn't know, since it belongs to a newer version.

It upgrades databases from revision `0009` onwards. Older ones fail because of known problems in migrations `0008` and `0009`. It waits up to 60 seconds for the database to become reachable, and copies that run at the same time wait for each other. It doesn't migrate the frontend's better-auth tables.

To write a migration, change the models, then run `pnpm db:revision -m "add widgets"` from the repo root. It runs `alembic revision --autogenerate`, which compares the models with the database and writes a new file to `packages/services/migrations/versions/`. Autogenerate ignores the `text_annotations_part_N` partitions, the per-partition foreign keys that refer to them, and objects owned by extensions.

Review the generated file before you commit it. Autogenerate misses some changes, such as renames (it sees a drop and an add), server defaults, and custom DDL, so edit the file by hand when it does.

## Running the API

```bash
pnpm --filter @lang3s/backend dev        # or `pnpm dev` from the root to start the frontend as well
```

The service listens on `MAIN_API_PORT` (default `23000`) under `/api/py`. The interactive docs are at `/api/py/docs`, and the OpenAPI schema, which the frontend generates its client from, is at `/api/py/openapi.json`.

`GET /health` returns 200 when Postgres and Redis both respond, and 503 otherwise. The reason for a 503 is only in the log. It needs no sign-in.

Every other route needs a bearer JWT issued by the frontend's better-auth server. The service verifies tokens against `${AUTH_URL}/api/auth/jwks` and checks per-route permissions from the token's role.

## Measuring search

These commands measure how well keyword, semantic and hybrid sentence search find passages with known answers, in English, Spanish and Japanese. They use [MIRACL](https://huggingface.co/datasets/miracl/miracl) (Apache 2.0). From the repo root:

```bash
pnpm --filter @lang3s/backend run uv python -m lang3s.services.evaluation build-sample --output-dir /path/to/sample
pnpm --filter @lang3s/backend run uv python -m lang3s.services.evaluation score /path/to/sample
```

- **`build-sample`** writes the questions, their judged passages and 20,000 random other passages per language to a new directory. It downloads 7.7 GB once, into the Hugging Face cache. The same `--seed` and `--other-passages` give the same sample.
- **`score`** prints nDCG@10 and recall@100 for each language, search mode and keyword tokenizer, with the questions as written and as short search terms. It also prints which share of the passages each minimum similarity keeps. Scores on a sample are higher than on all of MIRACL, so compare them only with each other.
- **Database:** `score` creates its own database on the server of `DATABASE_URL` for each language, and drops it afterwards. It never opens the database that `DATABASE_URL` names. The user must be allowed to create databases and the [extensions](#requirements). If the process is killed, drop the leftover `lang3s_search_check_...` database by hand.
- **Speed:** `score` embeds 100,000 or more sentences per language. Set `EMBEDDER_INFERENCE_DEVICE` to `cuda` or `mps` to make that much faster.

## Docker image

To run all of Lang3s with Docker Compose, see the [main README](../README.md#run-with-docker).

One image runs the API, the annotation worker and the database migrations. Build it from the repo root:

```bash
docker build -f docker/backend/Dockerfile -t lang3s-backend .
```

| Role | Command |
| --- | --- |
| API (the default) | `python -m lang3s.services.apps.main` |
| Annotation worker | `python -m lang3s.services.apps.annotation` |
| Create or migrate the database | `python -m lang3s.services.db prepare` |

For example, to start the worker, with the settings below in `lang3s.env`:

```bash
docker run --env-file lang3s.env -v lang3s-filestore:/filestore lang3s-backend python -m lang3s.services.apps.annotation
```

- **Storage:** mount one volume at `/filestore` in both the API and the worker. It holds the analytics files and the models. The processes run as user `10001`, which must be able to write to it. They write nowhere else except `/tmp`, so the container also runs with `--read-only --tmpfs /tmp`.
- **Models:** the English, Spanish and Japanese spaCy models are in the image. The Hugging Face models are read from the cache at `/filestore/huggingface`, and nothing is downloaded. To use another `NER_MODEL`, add it to that cache, or set `HF_HUB_OFFLINE=0` to download it when it is first used.
- **Memory:** each annotation worker process needs about 2.6 GB. Allow for that before you raise `ANNOTATION_NUM_WORKERS`.
- **Stopping:** after `SIGTERM`, the API gives open requests 10 seconds and exits within about 20 seconds, even if a topic job is still running. The annotation worker exits within a few seconds without waiting for the documents it is working on. They stay in Redis, and the next start annotates them again. A batch of documents that crashes the worker 3 times counts as failed.
- **One annotation service:** a second one that uses the same Redis only waits until the first has stopped, or up to 30 seconds after it was killed. To annotate faster, raise `ANNOTATION_NUM_WORKERS` instead.

## Postgres image

Postgres with the extensions Lang3s needs. Build it from the repo root:

```bash
docker build -f docker/postgres/Dockerfile -t lang3s-postgres .
```

Run it with the password in the file `postgres_password`:

```bash
docker run -v lang3s-postgres:/var/lib/postgresql/data -v "$PWD/postgres_password:/run/secrets/POSTGRES_PASSWORD:ro" -p 127.0.0.1:5432:5432 lang3s-postgres
```

- **Contents:** Postgres 17.12, PGroonga 4.1.1 and pgvector 0.8.7, with an empty database named `lang3s`. `python -m lang3s.services.db prepare` creates the extensions and tables in it.
- **Password:** it is read only from the file, and the user is `postgres`. User `999` must be able to read the file, and the container does not start without it. The password is set when a new database is created, so changing the file later does not change it.
- **Memory:** `MAINTENANCE_WORK_MEM` (default `256MB`) and `MAX_PARALLEL_MAINTENANCE_WORKERS` (default `2`) control how fast indexes are built. Write units as Postgres does, such as `MB` or `GB`: they are case-sensitive. To change any other setting, add `-c name=value` after the image name.
- **Storage:** mount a volume at `/var/lib/postgresql/data`, so that the data survives when the container is replaced. A host folder used instead of a volume must be owned by user `999`.

### Databases for development

[`docker/compose.dev.yaml`](../docker/compose.dev.yaml) runs this Postgres image and Redis for `pnpm dev`, reachable only from your own machine. From the repo root:

```bash
mkdir -p -m 700 docker/secrets
[ -e docker/secrets/POSTGRES_PASSWORD ] || openssl rand -hex 32 > docker/secrets/POSTGRES_PASSWORD
chmod 644 docker/secrets/POSTGRES_PASSWORD
docker compose -f docker/compose.dev.yaml up --wait
```

The first start builds the Postgres image. Then, in the repo-root `.env`, set `REDIS_HOST=localhost` and `DATABASE_URL=postgresql://postgres:<password>@localhost:5432/lang3s` with the password from that file, and run `pnpm db:push` and `pnpm dev`.

- **Ports:** it uses 5432 and 6379, the same as other local Postgres and Redis servers. Stop those first, or this one does not start.
- **Data:** `docker compose -f docker/compose.dev.yaml down` keeps the data, and `down -v` deletes it. It is separate from the data of the [whole app in Docker](../README.md#run-with-docker). Both read the same password file, so keep that file if you already use one of them.

## Models image

The models, and a script that copies them to the filestore volume. The custom models exist only in the maintainer's filestore, so only the maintainer can build it. From the repo root, with the filestore folder and a version for the models:

```bash
python3 docker/models/build.py /path/to/filestore 1.0.0                                          # local: lang3s-models:1.0.0
python3 docker/models/build.py /path/to/filestore 1.0.0 --push ghcr.io/dbracewell/lang3s-models  # publish for amd64 and arm64
```

Run `docker login ghcr.io` before you publish. Choose a new version for every change, and never publish the same version twice.

Run it with the volume of the [backend image](#docker-image), before the API and the worker start:

```bash
docker run --rm -v lang3s-filestore:/filestore lang3s-models:1.0.0
```

- **Contents:** the embedding model, the `phrase_chunk` and `event_trigger` adapters, GLiNER with the `BAAI/bge-small-en-v1.5` files it needs, and f-coref. `docker run --rm lang3s-models:1.0.0 cat /models/MODELS.md` shows their sources, licenses and links to the Creative Commons licenses. The texts of the MIT and Apache licenses are in `/models/LICENSES`, and `/models/SHA256SUMS` lists the checksums.
- **Changing a model:** `docker/models/licenses.json` holds the licenses, sources and Hugging Face revisions, and `docker/models/LICENSES` the license texts it names. A new revision also needs new checksums in `docker/models/Dockerfile`. The build stops and names what is missing if a file or a license entry is absent. It refuses the older embedding model and `phrase_chunk` adapter, which have no `README.md`.
- **Upgrades:** a new version replaces the model files that differ, then removes those that only earlier versions had. It leaves everything else on the volume as it was, including the topic reducer and the analytics files. Stop the API and the worker first, and start them again afterwards.
- **Same version:** if the version is already installed, only the presence and size of each file are checked, and nothing is copied. To check and repair the contents too, delete `models/.lang3s-models/installed` on the volume and run the image again.
- **Failures:** if a copy fails or is interrupted, the container exits with an error. Run it again to complete the volume. The volume needs about 2.3 GB, and during an upgrade up to as much again. User `10001` must be able to write to it.
- **Stored embeddings:** they are not recomputed. After a change of the embedding model, the embeddings in the database no longer match new ones until you recompute them.

## Checking the images

[`docker/check_stack.py`](../docker/check_stack.py) checks the built images, then starts all of Lang3s with them twice: with a new database, and with an older one that has to be upgraded without losing a row. CI does the same for pull requests that change the images. From the repo root:

```bash
docker compose -f docker/compose.yaml -f docker/compose.build.yaml build migrate frontend database
python3 docker/check_stack.py
python3 docker/check_stack.py --upgrade
```

With `--upgrade`, it runs the real `install.sh` instead: it installs a version with the older database, upgrades it, and restores the backup. Both versions use the images you built.

- **Isolation:** the stack has its own name, secrets, volumes and ports, and is removed at the end. It does not touch your other containers or `docker/secrets`.
- **colima on macOS:** only your home folder is shared with Docker, so the temporary folder must be in it: `mkdir -p ~/tmp && TMPDIR=~/tmp python3 docker/check_stack.py`.
- **Not checked:** the models image, the annotation worker, HTTPS, and platforms other than your own.

## Publishing a release

A pushed version tag starts [the release workflow](../.github/workflows/release.yml). It builds the backend, frontend and Postgres images for amd64 and arm64, checks them as above, `install.sh` included, and scans them for critical vulnerabilities that have a fix. Only then does it publish the images and a GitHub Release with `install.sh`, `compose.yaml` and their checksums.

Do this once, in this order:

1. Name the repository `lang3s`, because the install command in the [README](../README.md#run-with-docker) uses that name, and make it public. On normal GitHub plans, the attestations need that.
2. Publish the [models image](#models-image), and set its package `lang3s-models` to public: on your GitHub profile, open Packages, the package, Package settings, then Change visibility. The workflow stops if the models version in `docker/compose.yaml` cannot be downloaded without signing in.
3. Run the workflow by hand from `main` (Actions, Release, Run workflow). This is a rehearsal: it builds and checks everything, and publishes no tag and no release. It does upload the images without a tag.
4. Set the packages `lang3s-backend`, `lang3s-frontend` and `lang3s-postgres` to public in the same way. The rehearsal created them, and GitHub creates packages as private.

For each release:

1. Raise `version` in the root `package.json`, and describe the release in `CHANGELOG.md` under a heading with that version, such as `## 1.2.0`. For the first release, 1.0.0, both are already there.
2. Merge this into `main`.
3. Push the tag, which is the version with a `v` in front:

```bash
git switch main && git pull
git tag v1.2.0
git push origin v1.2.0
```

- **Pre-releases:** a version such as `1.2.0-rc.1` is marked as a pre-release and does not move `latest`. Neither does a fix for an older version.
- **If a run fails halfway:** use "Re-run failed jobs" within a day, because the list of built images is kept that long. Version tags that are already published stay, and the run completes the rest. "Re-run all jobs" builds the images again and replaces those of this version, so use it only if the release is not out yet. If the code has to change, publish a new version.

To check that an image was built by this workflow, sign in with `gh auth login`, then run this with the owner and name of the repository. In the address of the image, the owner has to be lowercase:

```bash
gh attestation verify oci://ghcr.io/owner/lang3s-backend:VERSION --repo OWNER/REPO
```

## Configuration

All settings live in `lang3s.core.config`. They come from environment variables, then the dotenv file named by `LANG3S_ENV_FILE`, then Docker secrets under `/run/secrets`. When `LANG3S_ENV_FILE` is unset, no dotenv file is read, and when it names a missing file, startup fails. The `dev` script (and so `pnpm dev`) sets `LANG3S_ENV_FILE=../.env`, the repo-root `.env` the frontend also reads. The ones you'll usually set:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Postgres connection string, including credentials. **Required** by the API, and there is no default. In containers, mount it as the Docker secret `/run/secrets/DATABASE_URL`. The environment variable, or the `LANG3S_ENV_FILE` file, wins over the secret. |
| `AUTH_URL` | Base URL at which the backend reaches the frontend, used to fetch the JWKS and check API keys. May be an internal address |
| `JWT_ISSUER` | Issuer and audience every JWT must carry (default `AUTH_URL`). Must equal the frontend's `JWT_ISSUER`; set it when `AUTH_URL` differs from the frontend's first origin |
| `CORS_ALLOWED_ORIGINS` | Allowed browser origins (default `http://localhost:5173`) |
| `MAIN_API_PORT` | API port (default `23000`) |
| `REDIS_HOST` | Redis host (default `localhost`) |
| `ANNOTATION_NUM_WORKERS` | Annotation worker processes (default `1`). `--num-workers` overrides it, and `pnpm dev` passes `3` |
| `AGENT_BASE_URL` | Base URL of the OpenAI-compatible LLM endpoint that names topics. Optional: when unset, topics get keyword names. For OpenAI itself, set `https://api.openai.com/v1` |
| `AGENT_MODEL` | Model the LLM endpoint should use (default `google/gemma-4-E2B-it`) |
| `AGENT_API_KEY` | API key for the LLM endpoint. Leave it unset when the endpoint needs none. In containers, mount it as the Docker secret `/run/secrets/AGENT_API_KEY`. The environment variable, or the `LANG3S_ENV_FILE` file, wins over the secret |
| `NER_MODEL`, `NER_INFERENCE_DEVICE`, `TAGGER_INFERENCE_DEVICE` | Model choice and device (`cpu`, `cuda`, `mps`) |

See `packages/core/src/lang3s/core/config.py` for the full list, including the topic-model thresholds.

## Development

| Task | Command (from the repo root) |
| --- | --- |
| Tests | `pnpm --filter @lang3s/backend test`, or one package: `pnpm uv run pytest packages/nlp` |
| Lint | `pnpm --filter @lang3s/backend lint` (ruff) |
| Type check | `pnpm --filter @lang3s/backend typecheck` (basedpyright) |
| Import boundaries and declared deps | `pnpm --filter @lang3s/backend check-deps` |

- **Tests** sit in each package's `tests/` folder. They mock the database and heavy models, so they don't need a GPU, a network connection, or downloaded models.
- **Dependencies:** declare every third-party import in the importing package's own `pyproject.toml`, even when another workspace package already pulls it in. `tach check-external` fails otherwise. Add one with `uv add --package lang3s-<name> <dep>`.
- **Layering:** the rules are in [`.importlinter`](.importlinter). The external dependency check is configured in [`tach.toml`](tach.toml).
- **Service domains** live in `packages/services/src/lang3s/services/domain/<name>/`. Each one splits into `models.py` (SQLAlchemy), `schemas.py` (Pydantic), `repository.py`, and `router.py`. Copy an existing domain when you add one.

## License

AGPL-3.0-or-later. See [LICENSE](../LICENSE).
