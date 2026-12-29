# Lang3s

Lang3s turns a collection of documents into data you can explore. It finds the people, organizations, places, events, key phrases and topics in the text, and a web app lets you search, filter and chart what it found.

It has two parts: a Python library and API for the text analysis, and a SvelteKit web app. It runs on your own machine with Docker, and a large language model is optional.

## Docs by area

- Frontend: [`frontend/README.md`](frontend/README.md)
- Backend: [`backend/README.md`](backend/README.md)

## Run with Docker

[`docker/compose.yaml`](docker/compose.yaml) runs the whole app. It needs only the secret files described below, in a folder named `secrets` beside it.

The images are not published yet, so for now you need a source checkout, and you [build the images](#build-the-images) yourself.

### What you need

- Docker Engine 25 or newer, with Docker Compose 2.24 or newer.
- Memory: about 2.6 GB for each annotation worker (one by default), plus what the API and the database use. In Docker Desktop, raise the memory limit if it is lower.
- Disk: about 2.3 GB for the installed models, plus the images and your documents.
- Ports 80 and 443 free on this machine, or [other ports](#settings).

### Create the secrets

Do this once, in the folder that holds `compose.yaml` (`docker` in a checkout):

```bash
mkdir -m 700 secrets
password=$(openssl rand -hex 32)
echo "$password" > secrets/POSTGRES_PASSWORD
echo "postgresql://postgres:$password@database:5432/lang3s" > secrets/DATABASE_URL
openssl rand -hex 32 > secrets/BETTER_AUTH_SECRET
openssl rand -hex 32 > secrets/ADMIN_PASSPHRASE
openssl rand -hex 32 > secrets/SYSTEM_KEY
touch secrets/AGENT_API_KEY   # stays empty unless your LLM needs a key
chmod 644 secrets/*
```

- The files must be readable by everyone (`644`), because the containers read them as users that do not exist on your machine. The folder is private (`700`), so other users of the machine still cannot reach them.
- Keep a copy of the folder. The database password is set when the database is created, so changing the files later locks Lang3s out of it.

### Build the images

Skip this once the images are published. From the root of the checkout, build the models image as described in the [backend README](backend/README.md#models-image). It needs the maintainer's model files:

```bash
python3 docker/models/build.py /path/to/filestore 1.0.0
```

Then build the others. Repeat this after every code change:

```bash
cd docker
docker compose -f compose.yaml -f compose.build.yaml build migrate frontend database
```

### Start and stop

With images you built, in the `docker` folder:

```bash
docker compose -f compose.yaml -f compose.build.yaml up --wait
```

With published images, this is only `docker compose up --wait`. The first start takes several minutes, because the models are copied and the database is created.

Open <http://localhost>. The first page asks for a passphrase, which is in `secrets/ADMIN_PASSPHRASE`, and creates the admin account.

If the start fails, see which step did, then read its log:

```bash
docker compose ps -a          # look for "unhealthy", or "Exited" with a code other than 0
docker compose logs migrate
```

`migrate` and `models` run once and exit. "Exited (0)" is normal for them. The API and the annotation worker start only after both succeed.

```bash
docker compose down           # stops Lang3s and keeps all data
docker compose down -v        # also deletes all data: accounts, documents and results
```

You can stop Lang3s during an annotation job. The job continues after the restart, and the documents that were being processed are annotated again. If the annotation worker was killed instead of stopped, it may wait up to 30 seconds before it continues.

### Settings

Put these in a file named `.env` beside `compose.yaml`, one `NAME=value` per line, then run the start command again.

| Setting | Purpose |
| --- | --- |
| `LANG3S_LAN_ADDRESS` | This machine's address on your network, such as `192.168.1.20`, to use Lang3s from other machines at `http://192.168.1.20` |
| `LANG3S_DOMAIN` | A domain, such as `lang3s.example.com`, to use Lang3s at `https://lang3s.example.com` |
| `LANG3S_HTTP_PORT`, `LANG3S_HTTPS_PORT` | Other ports than 80 and 443. With `LANG3S_HTTP_PORT=8080`, open `http://localhost:8080` |
| `ANNOTATION_NUM_WORKERS` | Annotation workers (default `1`). More are faster, and each needs about 2.6 GB of memory |
| `AGENT_BASE_URL`, `AGENT_MODEL` | An LLM that names topics, see below |
| `LANG3S_VERSION`, `LANG3S_MODELS_VERSION` | Versions of the published images (default `latest`) and of the models (default `1.0.0`) |

- **Addresses:** sign-in works only at `localhost` and at the addresses set here. Any other address shows the pages but refuses changes.
- **Domain:** its DNS record must point to this machine, and ports 80 and 443 must be reachable from the internet. The certificate is then requested and renewed automatically, and HTTP at the domain redirects to HTTPS. Keep the default ports when you use a domain.
- **LLM (optional):** without one, topics get keyword names. `AGENT_BASE_URL` is the address of an OpenAI-compatible server. For one on this machine, use `host.docker.internal` instead of `localhost`, such as `http://host.docker.internal:8000/v1`. On Linux, that server must also accept connections from outside `localhost`. If it needs a key, put the key in `secrets/AGENT_API_KEY` and run `docker compose restart api`.

### Known limits

- Lang3s limits sign-in attempts and API key checks per client address. Docker on macOS and Windows usually hides the addresses of clients on the network, so they all share one limit. The same can happen on Linux to clients that connect over IPv6.

## License

This project is licensed under **GPL-3.0-or-later**. See [`LICENSE`](LICENSE).

### Third-party data

- **FrameNet:** [`event_lexicon.json`](backend/packages/nlp/src/lang3s/nlp/pipeline/event/event_lexicon.json) and [`verb_ontology.json`](backend/packages/nlp/src/lang3s/nlp/ontology/verb_ontology.json) are based on data from [FrameNet](https://framenet.icsi.berkeley.edu/) 1.7, a project of the International Computer Science Institute in Berkeley, California. They were selected, renamed and regrouped for Lang3s. FrameNet is available under a Creative Commons Attribution license ([3.0](https://creativecommons.org/licenses/by/3.0/) according to NLTK). See Fillmore, C. J. and Baker, C. F. (2010). A Frames Approach to Semantic Analysis. In B. Heine and H. Narrog (Eds.), *The Oxford Handbook of Linguistic Analysis*. Oxford University Press.
- **Word lists for coreference:** their sources, such as Wikipedia and WordNet, are listed in [`NOTICE`](backend/packages/nlp/src/lang3s/nlp/pipeline/coref/NOTICE).
- **Models:** the models image has its own licenses, listed in [`licenses.json`](docker/models/licenses.json).
