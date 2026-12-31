# Lang3s

Lang3s turns a collection of documents into data you can explore. It finds the people, organizations, places, events, key phrases and topics in the text, and a web app lets you search, filter and chart what it found.

It has two parts: a Python library and API for the text analysis, and a SvelteKit web app. It runs on your own machine with Docker, and a large language model is optional.

## Docs by area

- Frontend: [`frontend/README.md`](frontend/README.md)
- Backend: [`backend/README.md`](backend/README.md)

## Run with Docker

This installs the latest release into a new folder named `lang3s`, and starts it:

```bash
curl -fsSL https://github.com/dbracewell/lang3s/releases/latest/download/install.sh | sh
```

It works from the first release on. There is none yet, so for now you need a [source checkout](#run-from-a-source-checkout).

A folder and options go after `sh -s --`:

```bash
curl -fsSL https://github.com/dbracewell/lang3s/releases/latest/download/install.sh | sh -s -- my-folder --domain lang3s.example.com
```

| Option | Purpose |
| --- | --- |
| `--version V` | Another release than the latest, such as `1.2.0` |
| `--address A` | One more name or IPv4 address of this machine, such as `nas.local`, to use Lang3s at `http://nas.local` |
| `--domain D` | A domain, to use Lang3s with HTTPS |
| `--http-port N`, `--https-port N` | Other ports than 80 and 443 |
| `--llm-url U` | The address of an LLM that names topics |
| `--llm-model M` | The model that the LLM server should use |
| `--llm-key-file F` | A file with the key for the LLM. Without it, the installer asks for the key if you gave `--llm-url` and there is a terminal |
| `--restore BACKUP`, `--yes` | [Restores a backup](#restore-a-backup), with `--yes` without asking |

[Settings](#settings) says more about addresses, domains and LLMs.

The installer first checks Docker, the free disk space and the ports, and changes nothing if something is missing. It cannot check the memory, the disk limit of Docker's virtual machine (as in Docker Desktop), or whether Docker on macOS may read the folder. A folder inside your home folder normally works. Then the installer creates these in the folder:

- `compose.yaml`, which describes the services. It is checked against the checksum of the release.
- `.env`, with your options and the address of this machine in your network, if it finds one.
- `secrets`, with a random value for each secret. It keeps the ones that are already there. **Keep a copy of this folder:** the database password is set when the database is created, so without it Lang3s is locked out of its data.

At the end it prints the addresses to open. The first page asks for a passphrase, which is in `secrets/ADMIN_PASSPHRASE`, and creates the admin account.

In a folder that already has Lang3s, the same command [upgrades it](#upgrade).

### What you need

- Linux, macOS, or Windows with WSL.
- Docker Engine 25 or newer, with Docker Compose 2.24 or newer.
- Memory: about 2.6 GB for each annotation worker (one by default), plus what the API and the database use. In Docker Desktop, raise the memory limit if it is lower.
- Disk: 15 GB free for the images and models, plus space for your documents. Docker Desktop and Colima keep them on a virtual disk with its own limit, which the installer cannot check.
- On macOS, a folder that Docker can read. Any folder in your home folder works by default. Colima, for example, cannot read `/tmp`.
- Ports 80 and 443 free on this machine, or other ports.

### Start and stop

Run these in the folder that holds `compose.yaml`:

```bash
docker compose up --wait      # starts Lang3s
docker compose down           # stops Lang3s and keeps all data
docker compose down -v        # also deletes all data: accounts, documents and results
```

The first start takes several minutes, because the models are copied and the database is created. If a start fails, see which step did, then read its log:

```bash
docker compose ps -a          # look for "unhealthy", or "Exited" with a code other than 0
docker compose logs migrate
```

`migrate` and `models` run once and exit. "Exited (0)" is normal for them. The API and the annotation worker start only after both succeed.

You can stop Lang3s during an annotation job. The job continues after the restart, and the documents that were being processed are annotated again. If the annotation worker was killed instead of stopped, it may wait up to 30 seconds before it continues.

### Settings

These are in the file `.env` beside `compose.yaml`, one `NAME=value` per line. The installer writes the ones it knows. To change or add one, edit the file, then run the start command again.

| Setting | Purpose |
| --- | --- |
| `LANG3S_LAN_ADDRESS` | This machine's address on your network, such as `192.168.1.20`, to use Lang3s from other machines at `http://192.168.1.20` |
| `LANG3S_EXTRA_ADDRESS` | One more name or address of this machine, such as `nas.local`, to use Lang3s at `http://nas.local` |
| `LANG3S_DOMAIN` | A domain, such as `lang3s.example.com`, to use Lang3s at `https://lang3s.example.com` |
| `LANG3S_HTTP_PORT`, `LANG3S_HTTPS_PORT` | Other ports than 80 and 443. With `LANG3S_HTTP_PORT=8080`, open `http://localhost:8080` |
| `ANNOTATION_NUM_WORKERS` | Annotation workers (default `1`). More are faster, and each needs about 2.6 GB of memory |
| `AGENT_BASE_URL`, `AGENT_MODEL` | An LLM that names topics, see below |
| `LANG3S_VERSION`, `LANG3S_MODELS_VERSION` | Only for the `compose.yaml` of a source checkout: versions of the published images (default `latest`) and of the models (default `1.0.0`). A release names its own versions |

- **Addresses:** sign-in works only at `localhost` and at the addresses set here. Any other address shows the pages but refuses changes.
- **Domain:** its DNS record must point to this machine, and ports 80 and 443 must be reachable from the internet. The certificate is then requested and renewed automatically, and HTTP at the domain redirects to HTTPS. Keep the default ports when you use a domain.
- **LLM (optional):** without one, topics get keyword names. `AGENT_BASE_URL` is the address of an OpenAI-compatible server. For one on this machine, use `host.docker.internal` instead of `localhost`, such as `http://host.docker.internal:8000/v1`. On Linux, that server must also accept connections from outside `localhost`. If it needs a key, put the key in `secrets/AGENT_API_KEY` and run `docker compose restart api`.

### Upgrade

Run the install command again, with the same folder:

```bash
curl -fsSL https://github.com/dbracewell/lang3s/releases/latest/download/install.sh | sh -s -- my-folder
```

Leave out `-s -- my-folder` if you installed into the default folder `lang3s`, and run the command where that folder is.

The installer downloads the new version while the old one still runs. Then it stops Lang3s, makes a [backup](#backups), and starts the new version, which updates the database. Lang3s is not available from the stop until the new version runs.

- **Settings:** your secrets and `.env` are kept. To change an address, a port or the LLM, edit [`.env`](#settings). The installer accepts no options for them here.
- **`compose.yaml` is replaced.** Changes that you made in it are lost, except in the backup.
- **If the download or the backup fails,** or there is too little space for the backup, the old version goes on running or is started again.
- **If the new version does not start,** the installer prints the command that restores the old one.
- **Versions:** `--version V` chooses another release than the latest. An older version than the installed one is refused, because it cannot use a database that a newer one has updated. Restore a backup instead.

### Backups

Each upgrade creates a folder such as `backups/2027-01-31-093000-1.2.0` in the folder of Lang3s, named after the time and the version that it backs up. It contains:

- `database.dump`: documents, results and jobs, in the custom format of `pg_dump`
- `accounts.db`: users, sessions and API keys
- `secrets`, `.env` and `compose.yaml`

**A backup holds all secrets,** so keep it private. Only your user can open the `backups` folder.

The installer never deletes a backup. Delete old ones yourself when you need the space. They are on the same disk as Lang3s, so copy the ones that matter to another machine.

Some things are not in a backup: the models, the analytics files behind the charts, the queue of waiting jobs, and the certificates of a domain.

### Restore a backup

Give the installer the name of a folder in `backups`, or a path to it:

```bash
curl -fsSL https://github.com/dbracewell/lang3s/releases/latest/download/install.sh | sh -s -- my-folder --restore 2027-01-31-093000-1.2.0
```

This brings back the version, data, accounts, settings and secrets of the backup. **Everything that was added or changed after the backup is lost**, so it asks first. `--yes` skips the question. The database password is the only secret that stays as it is, because it belongs to the current database.

If the backup cannot be restored, for example because it is damaged, the current version is started again with its data. If the installer is interrupted while it replaces the data, it prints the command to run again.

After a restore:

- **Charts** can include documents that were added after the backup, until the analytics files are rebuilt. An admin can start that through the API. Create an API key on your profile page, then run:

    ```bash
    curl -X POST http://localhost/api/py/analytics/rebuild -H "Authorization: Bearer YOUR_API_KEY"
    ```

- **Jobs** that were added after the backup may fail, because their documents are gone.

### Run from a source checkout

This runs the code of the checkout, with images that you build. Use the `docker` folder, which holds [`compose.yaml`](docker/compose.yaml).

#### Create the secrets

Do this once, in the `docker` folder:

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

#### Build and start

From the root of the checkout, build the models image as described in the [backend README](backend/README.md#models-image). It needs the maintainer's model files:

```bash
python3 docker/models/build.py /path/to/filestore 1.0.0
```

Then build the others and start Lang3s. Repeat this after every code change:

```bash
cd docker
docker compose -f compose.yaml -f compose.build.yaml build migrate frontend database
docker compose -f compose.yaml -f compose.build.yaml up --wait
```

Open <http://localhost>, and enter the passphrase in `secrets/ADMIN_PASSPHRASE`. The other `docker compose` commands above work here too, except that starting always needs both files.

### Known limits

- Lang3s limits sign-in attempts and API key checks per client address. Docker on macOS and Windows usually hides the addresses of clients on the network, so they all share one limit. The same can happen on Linux to clients that connect over IPv6.

## License

This project is licensed under **AGPL-3.0-or-later**. See [`LICENSE`](LICENSE). If you run a modified version for others over a network, you must offer them its source code.

### Third-party data

- **FrameNet:** [`event_lexicon.json`](backend/packages/nlp/src/lang3s/nlp/pipeline/event/event_lexicon.json) and [`verb_ontology.json`](backend/packages/nlp/src/lang3s/nlp/ontology/verb_ontology.json) are based on data from [FrameNet](https://framenet.icsi.berkeley.edu/) 1.7, a project of the International Computer Science Institute in Berkeley, California. They were selected, renamed and regrouped for Lang3s. FrameNet is available under a Creative Commons Attribution license ([3.0](https://creativecommons.org/licenses/by/3.0/) according to NLTK). See Fillmore, C. J. and Baker, C. F. (2010). A Frames Approach to Semantic Analysis. In B. Heine and H. Narrog (Eds.), *The Oxford Handbook of Linguistic Analysis*. Oxford University Press.
- **Word lists for coreference:** their sources, such as Wikipedia and WordNet, are listed in [`NOTICE`](backend/packages/nlp/src/lang3s/nlp/pipeline/coref/NOTICE).
- **Models:** the models image has its own licenses, listed in [`licenses.json`](docker/models/licenses.json).
