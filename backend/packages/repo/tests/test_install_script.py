"""Stories 191-install-script and 192-upgrade-with-backup: `docker/install.sh`, as a release publishes it.

The script runs in an empty home folder, with stand-ins for the programs that look at the machine, the network or
Docker. The stand-in for Docker remembers which services run, what is in Postgres (a JSON file for each database) and
the accounts (a real SQLite file). A command in a container runs on this machine, with the paths of the container
replaced. What needs real containers is checked by `docker/check_stack.py` or by hand.
"""

import contextlib
import copy
import fcntl
import hashlib
import json
import os
import py_compile
import re
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import termios
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest

REPO = Path(__file__).resolve().parents[4]
PACKAGES = REPO / "frontend" / "node_modules"
REPOSITORY = "Example-Org/Renamed.App"
DOWNLOADS = f"https://github.com/{REPOSITORY}/releases/download"
RANDOM_SECRETS = ("POSTGRES_PASSWORD", "BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY")
SECRETS = {*RANDOM_SECRETS, "DATABASE_URL", "AGENT_API_KEY"}
LAN = "192.168.1.20"
SERVICES = ("annotation", "api", "database", "frontend", "proxy", "redis")  # Those that keep running.
WRITERS = {"annotation", "api", "frontend", "proxy"}  # Those that change the data, or let users do so.
TIMEOUT = 30  # Seconds. Only a script that hangs takes this long.

# A machine on which everything is fine. The tests change single values.
MACHINE: dict[str, Any] = {
    "system": "Linux",
    "missing": [],  # Programs that are not installed.
    "engine": "29.1.3",
    "daemon": True,
    "compose": "2.40.3",
    "docker_root": "/nonexistent/docker",  # As with Docker Desktop, where the folder is inside a virtual machine.
    "disks": {"/": 100},  # Free space in units of 10^9 bytes. The longest matching path counts.
    "busy": {},  # The exit code of curl for each port that is in use.
    "redirect": "https",  # The kind of address that a download leads to.
    "volumes": [],
    # What fails: a command of docker compose ("up", or "up 1.3.0" for one version), "database" or "frontend" (every
    # container of that image, also for one version), "pg_dump", "pg_dump empty", "pg_dump hangs", "pg_restore", "size"
    # (of the database), "auth" (every command that uses the auth database) or "auth after Postgres" (only those after
    # another database has become "lang3s").
    "fails": "",
    "database_size": 50_000_000,  # What Postgres says, in bytes.
    "time": None,  # Seconds since 1970, for a clock that stands still.
    "ip": f"1.1.1.1 via 192.168.1.1 dev eth0 src {LAN} uid 1000 \n    cache \n",
    "route": "   route to: default\ndestination: default\n  interface: en0\n      flags: <UP,GATEWAY,DONE,STATIC>\n",
    "ipconfig": {"en0": LAN},
}

# Every stand-in is this program under another name. They answer like the real ones, as far as a script may ask.
STAND_IN = r"""
import json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlsplit

here, name, args = Path(sys.argv[0]).parent, Path(sys.argv[0]).name, sys.argv[1:]
here = here.parent if here.name == "container" else here  # The programs that only containers have.
store = here / "daemon"  # Everything that Docker keeps.
machine = json.loads((here / "machine.json").read_text())


def log(file, entry):
    with (here / file).open("a") as out:
        out.write(json.dumps(entry) + "\n")


def unsupported(what):
    # Reported by Machine.check, also when the script ignores the error.
    log("problems.log", f"the stand-in does not know: {what}")
    sys.exit(f"{name}: unknown command: {what}")


def broken(what, version=""):
    return machine["fails"] in (what, f"{what} {version}")


def options(words, with_value):
    # The values of the options before the first other word, and the words after them.
    found, words = [], list(words)
    while words and words[0].startswith("-"):
        option, equals, value = words.pop(0).partition("=")
        if not equals and option in with_value:
            value = words.pop(0)
        found.append((option, value))
    return found, words


def fill(values, default):
    # Prints the Go template in --format or -f, or the default.
    template = next((args[i + 1] for i, arg in enumerate(args[:-1]) if arg in ("--format", "-f")), None)
    template = next((arg.partition("=")[2] for arg in args if arg.startswith("--format=")), template)
    if template == "json":
        return print(json.dumps(values))
    if template is None:
        return print(default)

    def value(match):
        if match[1] not in values:
            sys.exit("template: can't evaluate field " + match[1])
        return values[match[1]]

    print(re.sub(r"\{\{\s*(?:println\s+)?\.([\w.]+)\s*\}\}", value, template))


def compose():
    global args
    with_value = {"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile",
                  "--progress", "--ansi", "--parallel"}
    given, words = options(args[1:], with_value)
    if machine["compose"] is None:
        sys.exit("docker: 'compose' is not a docker command.")
    if words[:1] == ["version"]:
        short = "--short" in words
        number = machine["compose"]
        return fill({"version": number}, number if short else "Docker Compose version v" + number.lstrip("v"))

    def last(*names):
        return next((value for option, value in reversed(given) if option in names), None)

    file = last("-f", "--file") or os.environ.get("COMPOSE_FILE") or "compose.yaml"
    folder = last("--project-directory") or Path(file).parent
    env_file = last("--env-file") or os.environ.get("COMPOSE_ENV_FILES") or Path(folder, ".env")
    settings = {}
    if Path(env_file).is_file():
        for line in Path(env_file).read_text().splitlines():
            key, equals, value = line.partition("=")
            if equals and not key.startswith("#"):
                settings[key] = value.strip("'\"")
    # The environment wins over the file, also with an empty value.
    settings |= {key: value for key, value in os.environ.items() if re.match("LANG3S_|AGENT_BASE_URL|AGENT_MODEL", key)}
    project = last("-p", "--project-name") or os.environ.get("COMPOSE_PROJECT_NAME") or "lang3s-app"
    secrets = Path(folder, "secrets")
    command = words[0]
    log("compose.log", {
        "command": command,
        "options": words[1:],
        "file": str(Path(file).resolve()),
        "found": Path(file).is_file(),
        "project": project,
        "profiles": last("--profile") or os.environ.get("COMPOSE_PROFILES") or "",
        "settings": {key: value for key, value in settings.items() if value},
        "secrets": sorted(file.name for file in secrets.iterdir()) if secrets.is_dir() else [],
    })
    if not Path(file).is_file():
        sys.exit("no configuration file provided: not found")
    stack = Stack(Path(file).read_text(), secrets, settings)
    if command not in ("up", "pull") and broken(command, stack.version):
        sys.exit(f"docker compose {command} failed")
    with_value = {"-t", "--timeout", "--wait-timeout", "--policy", "--pull", "--scale", "-e", "--env", "-u", "--user",
                  "-w", "--workdir", "--entrypoint", "-v", "--volume", "--name", "--index", "--format", "--status",
                  "--filter", "-n", "--tail"}
    given, words = options(words[1:], with_value)
    if command in ("exec", "run"):
        if not {"-T", "--no-TTY", "--no-tty"} & {option for option, _ in given}:
            sys.exit("the input device is not a TTY")
        if command == "exec" and words[0] not in stack.running():
            sys.exit(f'service "{words[0]}" is not running')
        if command == "run":
            if words[0] != "frontend":
                unsupported(f"docker compose run {words[0]}")
            stack.fetch(["frontend"])
            stack.check_secrets("frontend")
            if broken("frontend", stack.images["lang3s-frontend"]):
                sys.exit("exec /usr/local/bin/docker-entrypoint.sh: exec format error")
            if "--no-deps" not in {option for option, _ in given}:
                stack.up(["redis"])
        return execute(words[0], words[1:], given, one_off=command == "run")
    actions = {"pull": stack.pull, "up": stack.up, "stop": stack.stop, "start": stack.start, "ps": stack.ps,
               "cp": copy, "logs": lambda words: None, "config": stack.config}
    if command not in actions:
        unsupported(f"docker compose {command}")
    if command in ("ps", "config", "up"):
        return actions[command](words, given)
    actions[command](words)


# --- What Docker keeps ---


def load(file, default):
    return json.loads((store / file).read_text()) if (store / file).is_file() else default


def save(file, value):
    (store / f"{file}.new").write_text(json.dumps(value))
    (store / f"{file}.new").replace(store / file)


def unhealthy(service, why):
    sys.exit(f"dependency failed to start: container lang3s-app-{service}-1 is unhealthy ({why})")


def migrate(releases, service, version):
    # A migration is never reversed, so an older version cannot use what a newer one has changed.
    if version in releases[:-1]:
        unhealthy(service, f"the data is from version {releases[-1]}")
    return releases if version in releases else [*releases, version]


def accounts():
    connection = sqlite3.connect(store / "accounts" / "auth.db")
    connection.execute("CREATE TABLE IF NOT EXISTS user (email TEXT UNIQUE)")
    connection.execute("CREATE TABLE IF NOT EXISTS release (version TEXT)")
    return connection


class Stack:
    # The services as one compose.yaml describes them.
    NEEDS = {"proxy": ["frontend", "api"], "frontend": ["redis"], "api": ["migrate", "redis"],
             "annotation": ["migrate", "redis"], "migrate": ["database"], "database": [], "redis": []}
    ORDER = ["database", "redis", "migrate", "annotation", "api", "frontend", "proxy"]
    IMAGES = {"proxy": "caddy", "redis": "redis", "frontend": "lang3s-frontend", "database": "lang3s-postgres",
              "models": "lang3s-models"}
    SECRETS = {"database": ["POSTGRES_PASSWORD"], "migrate": ["DATABASE_URL"], "annotation": ["DATABASE_URL"],
               "frontend": ["BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY"],
               "api": ["DATABASE_URL", "SYSTEM_KEY", "AGENT_API_KEY"]}

    def __init__(self, text, secrets, settings):
        self.images = dict(re.findall(r"^ *image: \S*?(lang3s-\w+|caddy|redis):(\S+)", text, re.MULTILINE))
        self.version = self.images.get("lang3s-backend")
        self.references = re.findall(r"^ *image: (\S+)", text, re.MULTILINE)
        self.secrets, self.settings = secrets, settings

    def running(self):
        return {name: made["version"] for name, made in load("containers.json", {}).items() if made["running"]}

    def set(self, service, running, version):
        save("containers.json", load("containers.json", {}) | {service: {"version": version, "running": running}})
        log("events.log", f"{'start' if running else 'stop'} {service} {version}")

    def fetch(self, services=None):
        names = {self.IMAGES.get(service, "lang3s-backend") for service in services or [*self.NEEDS, "models"]}
        wanted, have = {f"{name}:{self.images[name]}" for name in names}, load("images.json", [])
        if wanted <= set(have):
            return
        log("events.log", f"pull {self.version}")
        if broken("pull", self.version):
            sys.exit("Error response from daemon: Get https://ghcr.io/v2/: net/http: TLS handshake timeout")
        save("images.json", sorted({*have, *wanted}))

    def check_secrets(self, service):
        for file in self.SECRETS.get(service, []):
            # The containers read the files as users of their own.
            if not (self.secrets / file).is_file() or not (self.secrets / file).stat().st_mode & 4:
                sys.exit(f"the container of {service} cannot read the secret {file}")

    def pull(self, services):
        self.fetch(services)

    def up(self, services, given=()):
        keep = "--no-recreate" in {option for option, _ in given}
        self.fetch(services)
        wanted, found = [*(services or self.NEEDS)], set()
        while wanted:
            service = wanted.pop()
            found.add(service)
            wanted += self.NEEDS[service]
        for service in self.ORDER:
            if service == "proxy" and "api" in found and broken("up", self.version):
                unhealthy("api", "it cannot start")
            made = load("containers.json", {}).get(service)
            if service in found and keep and made:
                if not made["running"]:
                    self.run(service, made["version"])
            elif service in found and self.running().get(service) != self.version:
                self.check_secrets(service)
                self.stop([service])  # Compose replaces the container.
                self.run(service, self.version)
        if "api" in found and broken("up", self.version):
            unhealthy("api", "it cannot start")

    def start(self, services):
        # The containers as they were made, whatever compose.yaml says now.
        made = load("containers.json", {})
        if not made:
            sys.exit('service "proxy" has no container to start')
        for service in self.ORDER:
            if service in (services or made) and service in made and not made[service]["running"]:
                self.run(service, made[service]["version"])

    def run(self, service, version):
        if broken(service, version):
            self.set(service, False, version)
            unhealthy(service, "it cannot start")
        if service == "database" and not list((store / "databases").iterdir()):
            save("databases/lang3s", NEW_DATABASE)
            save("databases/postgres", NEW_DATABASE)
        elif service == "migrate":
            if not (store / "databases" / "lang3s").is_file():
                unhealthy("migrate", 'database "lang3s" does not exist')
            data = load("databases/lang3s", None)
            save("databases/lang3s", data | {"releases": migrate(data["releases"], "migrate", version)})
            return
        elif service == "frontend":
            try:
                connection = accounts()
                old = [release for release, in connection.execute("SELECT version FROM release ORDER BY rowid")]
                for release in migrate(old, "frontend", version)[len(old):]:
                    connection.execute("INSERT INTO release VALUES (?)", [release])
                connection.commit()
                connection.close()
            except sqlite3.DatabaseError as error:
                unhealthy("frontend", error)
        elif service == "proxy":
            ports = [self.settings.get("LANG3S_HTTP_PORT", "80"), self.settings.get("LANG3S_HTTPS_PORT", "443")]
            save("ports.json", ports)
        self.set(service, True, version)

    def stop(self, services):
        for service in reversed(self.ORDER):
            version = self.running().get(service)
            if version is None or services and service not in services:
                continue
            # Each service finishes its work first, so a backup from before that is not complete.
            if service in ("api", "annotation"):
                data = load("databases/lang3s", None)
                rows = sorted({*data["rows"], f"{service} {version}"})
                save("databases/lang3s", data | {"rows": rows})
            elif service == "frontend":
                self.add_user(f"{version}@example.com")
            self.set(service, False, version)

    def add_user(self, email):
        # Leaves the change in the -wal file, as a server that does not close the database.
        folder = store / "accounts"
        connection = accounts()
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("INSERT OR IGNORE INTO user VALUES (?)", [email])
        connection.commit()
        for file in ("auth.db", "auth.db-wal"):
            shutil.copy(folder / file, store / file)
        connection.close()
        for file in ("auth.db", "auth.db-wal"):
            shutil.move(store / file, folder / file)

    def ps(self, services, given):
        made, running = load("containers.json", {}), self.running()
        every = {"-a", "--all"} & {option for option, _ in given}
        names = [name for name in made if (every or name in running) and (not services or name in services)]
        if {"-q", "--quiet", "--services"} & {option for option, _ in given}:
            return print("".join(f"{name}\n" for name in names), end="")
        for name in names:
            fill({"Service": name, "State": "running" if name in running else "exited"}, name)

    def config(self, services, given):
        given = {option for option, _ in given}
        if "--images" in given:
            wanted = [self.IMAGES.get(service, "lang3s-backend") for service in services]
            found = [image for image in self.references if not wanted or any(f"{name}:" in image for name in wanted)]
            print("".join(f"{image}\n" for image in found), end="")
        elif not {"-q", "--quiet"} & given:
            unsupported("docker compose config")


# --- Commands in containers ---


def inside(service, extra=()):
    # Where the folders of a container are on this machine.
    (store / "tmp" / service).mkdir(parents=True, exist_ok=True)
    paths = {"/tmp": store / "tmp" / service, **dict(extra)}
    if service == "frontend":
        paths.setdefault("/data", store / "accounts")
    pattern = "|".join(re.escape(path) for path in sorted(paths, key=len, reverse=True))
    return lambda text: re.sub(rf"(?<![\w./-])({pattern})(?![\w.-])", lambda match: str(paths[match[1]]), text)


def execute(service, command, given, one_off):
    command = [value for option, value in given if option == "--entrypoint"] + command
    mounts = []
    for source, target in (value.split(":")[:2] for option, value in given if option in ("-v", "--volume")):
        if source != "lang3s-app_accounts" and not source.startswith(("/", ".")):
            unsupported(f"the volume {source}")
        mounts.append((target, store / "accounts" if source == "lang3s-app_accounts" else Path(source).resolve()))
    if one_off:
        if "--rm" not in {option for option, _ in given}:
            log("problems.log", "docker run without --rm leaves a container")
        shutil.rmtree(store / "tmp" / service, ignore_errors=True)
        if command[0].startswith("-"):  # As the entrypoint of the image does.
            command = ["node", *command]
    place = inside(service, mounts)
    replaced = (here / "events.log").is_file() and '"replace lang3s"' in (here / "events.log").read_text()
    no_accounts = broken("auth") or broken("auth after Postgres") and replaced
    if service == "frontend" and no_accounts and re.search("/data|AUTH_DATABASE_URL", " ".join(command)):
        sys.stdout.write("SQLite format 3\0")
        sys.stdout.flush()
        sys.exit("SqliteError: disk I/O error")
    tmp = place("/tmp")
    environment = {"PATH": f"{here}/container:{here}", "HOME": tmp, "TMPDIR": tmp}
    if service == "frontend":
        environment["AUTH_DATABASE_URL"] = place("/data/auth.db")
    for variable in (value for option, value in given if option in ("-e", "--env")):
        key, _, value = variable.partition("=")
        environment[key] = place(value)
    if service not in ("database", "frontend") or not shutil.which(command[0], path=environment["PATH"]):
        unsupported(f"{command[0]} in the container of {service}")
    result = subprocess.run([place(word) for word in command], cwd=store / "app", env=environment)
    if not sys.stdin.isatty():
        sys.stdin.buffer.read()
    sys.exit(result.returncode if result.returncode >= 0 else 128 - result.returncode)


def copy(words):
    paths = []
    for word in words:
        service, colon, path = word.partition(":")
        if word == "-" or colon and service not in ("database", "frontend"):
            unsupported(f"docker compose cp {word}")
        paths.append(inside(service)(path) if colon else word)
    shutil.copy(*paths)


def image():
    # docker run IMAGE, for the image of the frontend.
    given, words = options(args[1:], {"-v", "--volume", "-e", "--env", "-u", "--user", "--entrypoint", "--network",
                                      "-w", "--workdir", "--name", "--mount", "--pull", "--security-opt", "--tmpfs",
                                      "--cap-drop"})
    if "--mount" in dict(given) or "lang3s-frontend:" not in words[0]:
        unsupported("docker " + " ".join(args))
    stack = Stack(f"image: {words[0]}", None, {})
    stack.fetch(["frontend"])
    if broken("frontend", stack.images["lang3s-frontend"]):
        sys.exit("exec /usr/local/bin/docker-entrypoint.sh: exec format error")
    if not any(re.fullmatch("--interactive|-[a-z]*i[a-z]*", option) for option, _ in given):
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    execute("frontend", words[1:], given, one_off=True)


# --- Postgres ---

NEW_DATABASE = {"rows": [], "releases": []}


def getopt(with_value):
    # Options like those of the Postgres programs: -Fc, -tAc SQL, --format=custom, --format custom.
    long = {"username": "U", "host": "h", "port": "p", "dbname": "d", "file": "f", "format": "F", "command": "c",
            "set": "v", "variable": "v", "compress": "Z", "jobs": "j", "template": "T", "tuples-only": "t",
            "no-align": "A", "single-transaction": "1", "list": "l", "clean": "clean", "create": "C"}
    found, rest, words = {}, [], list(args)
    while words:
        word = words.pop(0)
        if word.startswith("--"):
            option, equals, value = word[2:].partition("=")
            option = long.get(option, option)
            if not equals and option in {*with_value, "maintenance-db", "lock-wait-timeout"}:
                value = words.pop(0)
            found.setdefault(option, []).append(value)
        elif word.startswith("-") and word != "-":
            letters = word[1:]
            while letters:
                option, letters = letters[0], letters[1:]
                if option in with_value:
                    value, letters = letters or words.pop(0), ""
                    found.setdefault(option, []).append(value)
                else:
                    found.setdefault(option, []).append("")
        else:
            rest.append(word)
    return found, rest


class SqlError(Exception):
    pass


def writers():
    made = load("containers.json", {})
    return [service for service in ("proxy", "frontend", "api", "annotation") if made.get(service, {}).get("running")]


def sql(statement, connected, show, in_transaction):
    folder, quoted = store / "databases", r'"?([\w.-]+)"?'

    def existing(database):
        if not (folder / database).is_file():
            raise SqlError(f'database "{database}" does not exist')
        if statement.split()[0].upper() in ("DROP", "ALTER") and (database == connected or writers()):
            raise SqlError(f'database "{database}" is being accessed by other users')
        return folder / database

    def free(database):
        if (folder / database).exists():
            raise SqlError(f'database "{database}" already exists')
        return folder / database

    def match(pattern):
        return re.match(pattern, statement, re.IGNORECASE | re.DOTALL)

    if found := match(rf"CREATE\s+DATABASE\s+{quoted}"):
        if in_transaction:
            raise SqlError("CREATE DATABASE cannot run inside a transaction block")
        free(found[1])
        save(f"databases/{found[1]}", NEW_DATABASE)
    elif found := match(rf"DROP\s+DATABASE\s+(IF\s+EXISTS\s+)?{quoted}"):
        if in_transaction:
            raise SqlError("DROP DATABASE cannot run inside a transaction block")
        if not found[1] or (folder / found[2]).exists():
            existing(found[2]).unlink()
    elif found := match(rf"ALTER\s+DATABASE\s+{quoted}\s+RENAME\s+TO\s+{quoted}"):
        existing(found[1]).rename(free(found[2]))
        if found[2] == "lang3s":
            log("events.log", "replace lang3s")
    elif found := match(rf"ALTER\s+DATABASE\s+{quoted}\s+(WITH\s+)?(ALLOW_CONNECTIONS|CONNECTION\s+LIMIT)"):
        if not (folder / found[1]).is_file():
            raise SqlError(f'database "{found[1]}" does not exist')
    elif match("SELECT.*pg_database_size"):
        if broken("size"):
            raise SqlError("could not open directory")
        divisor = re.search(r"/\s*(\d+)", statement)
        show("pg_database_size", [machine["database_size"] // int(divisor[1] if divisor else 1)])
    elif match("SELECT.*(pg_terminate_backend|pg_stat_activity)"):
        show("pg_terminate_backend", [])
    elif match(r"SELECT.*\bpg_database\b"):
        found = [word for word in re.findall(r"'([^']*)'", statement) if (folder / word).is_file()]
        if match(r"SELECT\s+EXISTS"):
            found = ["t" if found else "f"]
        elif match(r"SELECT\s+count"):
            found = [len(found)]
        elif not match(r"SELECT\s+(\w+\.)?datname"):
            found = [1] * len(found)
        show("datname", found)
    elif not match("(SET|CHECKPOINT|ANALYZE|VACUUM)\\b"):
        unsupported(statement)


def psql():
    given, rest = getopt("UhpdfcvFLoRP")
    connected = [*given.get("d", []), *rest, os.environ.get("PGDATABASE", "postgres")][0]
    if not (store / "databases" / connected).is_file():
        print(f'psql: error: FATAL:  database "{connected}" does not exist', file=sys.stderr)
        sys.exit(2)
    variables = dict(value.partition("=")[::2] for value in given.get("v", []))

    def show(title, values):
        if "t" not in given:
            print(f"{title}\n---")
        for value in values:
            print(value if "A" in given else f" {value}")

    texts = [(text, True) for text in given.get("c", [])]
    texts += [(sys.stdin.read() if file == "-" else Path(file).read_text(), False) for file in given.get("f", [])]
    for text, is_command in texts or [(sys.stdin.read(), False)]:
        if not is_command:
            for line in re.findall(r"^\\.*", text, re.MULTILINE):
                if not (found := re.match(r"\\set\s+(\w+)\s+(\w+)$", line.strip())):
                    unsupported(line)
                variables[found[1]] = found[2]
            text = re.sub(r"^\\.*|--.*", "", text, flags=re.MULTILINE)
            text = re.sub(r":(['\"])(\w+)\1", lambda match: match[1] + variables[match[2]] + match[1], text)
        statements = [statement.strip() for statement in text.split(";") if statement.strip()]
        before = failed = None

        def databases(contents=None):
            files = list((store / "databases").iterdir())
            if contents is None:
                return {file: file.read_text() for file in files}
            for file in {*files, *contents}:
                file.write_text(contents[file]) if file in contents else file.unlink()

        whole = "1" in given or is_command and len(statements) > 1
        if whole:
            before = databases()
        for statement in statements:
            word = statement.split()[0].upper()
            if word in ("BEGIN", "START"):
                before = databases()
            elif word in ("COMMIT", "END", "ROLLBACK"):
                if before is not None and (failed or word == "ROLLBACK"):
                    databases(before)
                before = None
            elif before is None or not failed:
                try:
                    sql(statement, connected, show, before is not None)
                except SqlError as error:
                    failed = error
                    print(f"ERROR:  {error}", file=sys.stderr)
                    if is_command or variables.get("ON_ERROR_STOP", "0") not in ("0", "off"):
                        break
        if before is not None and (failed or not whole):
            databases(before)
        if failed and (is_command or variables.get("ON_ERROR_STOP", "0") not in ("0", "off")):
            sys.exit(1 if is_command else 3)


def pg_dump():
    given, rest = getopt("UhpdfFZjnNtTE")
    log("events.log", "pg_dump")
    if busy := writers():
        log("problems.log", f"pg_dump while {busy} can still write")
    database = [*given.get("d", []), *rest][0]
    content = f"PGDMP{json.dumps(load(f'databases/{database}', None))}\nend"
    if given.get("F", ["plain"])[-1] not in ("c", "custom"):
        content = f"-- PostgreSQL database dump\n{content}"
    if broken("pg_dump empty"):
        content = ""
    elif broken("pg_dump") or broken("pg_dump hangs"):
        content = content[:20]
    with open(given["f"][-1], "w") if "f" in given else sys.stdout as out:
        out.write(content)
        out.flush()
        if broken("pg_dump hangs"):
            (here / "hangs").touch()
            time.sleep(60)
    if broken("pg_dump"):
        sys.exit("pg_dump: error: Dumping the contents of table failed: could not read block 7")


def pg_restore():
    given, rest = getopt("UhpdfFjnNtTILS")
    content = Path(rest[0]).read_text() if rest else sys.stdin.read()
    if not content.startswith("PGDMP"):
        sys.exit("pg_restore: error: input file does not appear to be a valid archive")
    if "l" in given:  # The list is at the start of the file, so it says nothing about the rest.
        return print("; Archive")
    if "d" not in given or "C" in given:
        unsupported("pg_restore without --dbname, or with --create")
    log("events.log", "pg_restore")
    target = store / "databases" / given["d"][-1]
    if not target.is_file():
        sys.exit(f'pg_restore: error: FATAL:  database "{target.name}" does not exist')
    if load(f"databases/{target.name}", None) != NEW_DATABASE and not {"c", "clean"} & set(given):
        sys.exit('pg_restore: error: relation "documents" already exists')
    if broken("pg_restore") or not content.endswith("end"):
        if "1" not in given:
            save(f"databases/{target.name}", NEW_DATABASE | {"rows": ["half of the rows"]})
        sys.exit("pg_restore: error: could not read from input file: end of file")
    save(f"databases/{target.name}", json.loads(content[5:-3]))


def database_program():
    given, rest = getopt("UhpEOTlD" if name == "createdb" else "Uhp")
    if name == "pg_isready":
        return
    if_exists = "IF EXISTS " if "if-exists" in given else ""
    statement = f"CREATE DATABASE {rest[0]}" if name == "createdb" else f"DROP DATABASE {if_exists}{rest[0]}"
    try:
        sql(statement, "postgres", None, False)
    except SqlError as error:
        sys.exit(f"{name}: error: {error}")


def date():
    formats = [arg[1:] for arg in args if arg.startswith("+")]
    if len(formats) != 1 or set(args) - {"-u", "--utc", "+" + formats[0]}:
        unsupported("date " + " ".join(args))
    print(time.strftime(formats[0], time.gmtime(machine["time"] or time.time())))


def docker():
    # Like a program that asks something. The script itself may be on the standard input.
    if not sys.stdin.isatty() and not {"exec", "run"} & set(args):
        sys.stdin.read()
    volumes = list(machine["volumes"]) + ["lang3s-app_database"] * any((store / "databases").iterdir())
    no_daemon = "failed to connect to the docker API at unix:///var/run/docker.sock: is the daemon running?"
    if args[:1] == ["compose"] and (machine["daemon"] or "version" in args):
        compose()
    elif args[:1] in (["info"], ["version"]):
        up = machine["daemon"]
        engine, root = (machine["engine"], machine["docker_root"]) if up else ("", "")
        if args[0] == "info":
            text = f"Client:\n Version:    29.9.9\n\nServer:\n Server Version: {engine}\n Docker Root Dir: {root}"
            fill({"ServerVersion": engine, "DockerRootDir": root}, text if up else "Client:\n Version:    29.9.9")
        else:
            text = "Client:\n Version:           29.9.9\n"
            text += f"\nServer:\n Engine:\n  Version:          {engine}" if up else ""
            fill({"Server.Version": engine, "Client.Version": "29.9.9"}, text)
        if not up:
            sys.exit(no_daemon)
    elif not machine["daemon"]:
        sys.exit(no_daemon)
    elif args[:2] == ["volume", "inspect"]:
        names = [word for word in args[2:] if word in volumes]
        if not names:
            sys.exit("Error response from daemon: get " + args[-1] + ": no such volume")
        fill({"Name": names[0]}, json.dumps([{"Name": name} for name in names]))
    elif args[:2] == ["volume", "ls"]:
        # Unless it is an expression with ^ and $, the filter also finds longer names.
        filters = re.findall(r"name=(\S+)", " ".join(args))
        names = [name for name in volumes if all(re.search(text, name) for text in filters)]
        plain = "-q" in args or "--quiet" in args or any("{{" in arg for arg in args)
        lines = names if plain else ["DRIVER    VOLUME NAME", *("local     " + name for name in names)]
        print("".join(line + "\n" for line in lines), end="")
    elif args[:1] == ["run"]:
        image()
    elif args[:2] == ["image", "inspect"]:
        if not any(args[-1].endswith(reference) for reference in load("images.json", [])):
            sys.exit(f"Error response from daemon: No such image: {args[-1]}")
    else:
        unsupported("docker " + " ".join(args))


def curl():
    # Serves ./served/TAG/NAME. Like curl with GitHub, it needs --location to get a file, and without --fail an error
    # page counts as a download.
    words, urls, outputs, flags = list(args), [], [], set()
    while words:
        word = words.pop(0)
        if re.match(r"[a-z]+://|(127\.0\.0\.1|localhost|\[::1\])(:|/|$)", word):
            urls.append(word if "://" in word else "http://" + word)
        elif word in ("--output", "--remote-name"):
            outputs.append(words.pop(0) if word == "--output" else None)
        elif word in ("--proto", "--proto-redir"):
            flags.add("https only" if words.pop(0) == "=https" else None)
        elif word.startswith("--"):
            flags.add({"--fail": "f", "--fail-with-body": "f", "--location": "L", "--noproxy": "noproxy"}.get(word))
        elif word.startswith("-"):
            letters, has_output, file = word[1:].partition("o")
            flags.update(letters)
            if has_output:
                outputs.append(file or words.pop(0))
            elif "O" in letters:
                outputs.append(None)
    for number, url in enumerate(urls):
        parts = urlsplit(url)
        if parts.hostname in ("127.0.0.1", "localhost", "::1"):
            if os.environ.get("http_proxy") and not {"noproxy"} & flags and not os.environ.get("no_proxy"):
                sys.exit(0)  # The answer of the proxy.
            port = parts.port or {"https": 443}.get(parts.scheme, 80)
            ours = str(port) in load("ports.json", []) and load("containers.json", {})["proxy"]["running"]
            code = 0 if ours else machine["busy"].get(str(port), 7)
            if code:
                sys.exit(code)
            continue
        log("downloads.log", url)
        if "L" in flags and machine["redirect"] != "https" and "https only" in flags:
            sys.exit(1)  # Otherwise it follows the address.
        file = here / "served" / "/".join(parts.path.split("/")[-2:])
        if not file.is_file() and "f" in flags:
            sys.exit(22)
        content = file.read_bytes() if file.is_file() else b"Not Found"
        content = content if "L" in flags else b""
        if number < len(outputs):
            Path(outputs[number] or file.name).write_bytes(content)
        else:
            sys.stdout.buffer.write(content)


def df():
    path = next((arg for arg in args if not arg.startswith("-")), ".")
    if not Path(path).exists():
        sys.exit(f"df: {path}: No such file or directory")
    path = Path(path).resolve()
    disk = max((disk for disk in machine["disks"] if path.is_relative_to(Path(disk).resolve())), key=len)
    letters = "".join(arg[1:] for arg in args if arg.startswith("-"))
    unit = 1024 if "k" in letters else 2**20 if "m" in letters else 512
    free = int(machine["disks"][disk] * 10**9 // unit)
    print(f"Filesystem {unit}-blocks Used Available Capacity Mounted on")
    print(f"/dev/disk3s1s1 {free * 3} {free * 2} {free} 67% {disk}")


def network():
    linux = machine["system"] == "Linux"
    if name == "ip" and linux and "route" in args and "get" in args and machine["ip"]:
        print(machine["ip"], end="")
    elif name == "route" and not linux and "get" in args and machine["route"]:
        print(machine["route"], end="")
    elif name == "ipconfig" and not linux and args[:1] == ["getifaddr"] and args[1] in machine["ipconfig"]:
        print(machine["ipconfig"][args[1]])
    else:
        sys.exit(name + ": Network is unreachable")


log("calls.log", [name, *args])
if name == "uname":
    print({"-m": "x86_64", "-a": machine["system"] + " host 6.8.0 x86_64"}.get("".join(args), machine["system"]))
elif name == "sudo":
    sys.exit("sudo: a password is required")
else:
    programs = {"docker": docker, "curl": curl, "df": df, "date": date, "psql": psql, "pg_dump": pg_dump,
                "pg_restore": pg_restore}
    programs |= dict.fromkeys(["createdb", "dropdb", "pg_isready"], database_program)
    programs.get(name, network)()
"""
STAND_INS = ("docker", "curl", "df", "date", "uname", "ip", "route", "ipconfig", "sudo")
DATABASE_PROGRAMS = ("psql", "pg_dump", "pg_restore", "createdb", "dropdb", "pg_isready")

# What a script may expect on every machine.
SHELL_TOOLS = (
    "awk basename bash cat chmod cmp cp cut dd dirname env expr false find grep head id ln ls mkdir mktemp mv od "
    "printf rm rmdir sed sh sleep sort stty tail tee test touch tr true tty uniq wc xargs"
).split()
SHA_TOOLS = ("sha256sum", "shasum")  # Each run has only one of them.
CONTAINER_TOOLS = ("du", "gzip", "gunzip", "tar", "node")  # Only for commands in containers.


@pytest.fixture(scope="module")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The stand-ins, and wrappers that record the arguments of the real tools.

    The tests link to these files, because macOS checks every new program, which is slow.
    """
    folder = tmp_path_factory.mktemp("programs")
    (folder / "container").mkdir()
    # A module, so that Python compiles it only once. The tests start it thousands of times.
    (folder / "module").mkdir()
    (folder / "module" / "stand_in.py").write_text(STAND_IN)
    py_compile.compile(str(folder / "module" / "stand_in.py"), doraise=True)
    run = f"import sys\nsys.path.insert(0, {str(folder / 'module')!r})\nimport stand_in\n"
    stand_ins = (*STAND_INS, *(f"container/{name}" for name in DATABASE_PROGRAMS))
    contents = {name: f"#!{sys.executable} -IS\n{run}" for name in stand_ins}
    for name in CONTAINER_TOOLS:
        if program := shutil.which(name):
            contents[f"container/{name}"] = f'#!/bin/sh\nPATH="{os.environ["PATH"]}" exec "{program}" "$@"\n'
    for name in (*SHELL_TOOLS, *SHA_TOOLS):
        if program := shutil.which(name, path=f"{os.environ['PATH']}:/usr/bin:/bin:/sbin"):
            # A tool may be a wrapper that needs the machine's PATH. Shells would pass that on to the script.
            path = "" if name in ("bash", "env", "sh", "xargs") else f'PATH="{os.environ["PATH"]}" '
            record = f"""printf '%s\\n' {name} "$@" >> "${{0%/*}}/tools.log"\n"""
            if name == "mktemp":  # On macOS it ignores TMPDIR without a template.
                record += '[ "$*" != -d ] || set -- -d "$TMPDIR/tmp.XXXXXX"\n'
            contents[name] = f'#!/bin/sh\n{record}{path}exec "{program}" "$@"\n'
    for name, content in contents.items():
        (folder / name).write_text(content)
        (folder / name).chmod(0o755)
    return folder


@pytest.fixture(scope="module")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The files of release 1.2.0, made by `docker/release.py` from this checkout."""
    root = tmp_path_factory.mktemp("release")
    (root / "docker").mkdir()
    for name in ("release.py", "install.sh", "compose.yaml"):
        shutil.copy(REPO / "docker" / name, root / "docker")
    (root / "package.json").write_text('{"version": "1.2.0"}')
    command = [sys.executable, "docker/release.py", "files", "--repository", REPOSITORY, "--out", "out"]
    subprocess.run(command, cwd=root, check=True, timeout=TIMEOUT)
    return root / "out"


class Machine:
    """A computer with an empty home folder. `state` is what the stand-ins report about it."""

    def __init__(self, root: Path, release: Path, programs: Path) -> None:
        self.root, self.release, self.programs = root, release, programs
        self.bin, self.home = root / "bin", root / "home"
        self.folder = self.home / "lang3s"
        self.state = copy.deepcopy(MACHINE)
        self.script = release / "install.sh"
        self.bin.mkdir(parents=True)
        self.home.mkdir()
        (root / "tmp").mkdir()
        # A release is only served under its own tag.
        shutil.copytree(release, self.bin / "served" / "v1.2.0")
        for folder in ("container", "daemon/accounts", "daemon/app", "daemon/databases"):
            (self.bin / folder).mkdir(parents=True)
        # With the packages of the image, such as better-sqlite3.
        (self.bin / "daemon" / "app" / "node_modules").symlink_to(PACKAGES)
        for program in (*programs.iterdir(), *(programs / "container").iterdir()):
            if program.is_file() and program.name not in SHA_TOOLS:
                (self.bin / program.relative_to(programs)).hardlink_to(program)

    def serve(self, version: str) -> bytes:
        """Publishes another release, and returns its compose.yaml. Its script is `self.newer`."""
        served = self.bin / "served" / f"v{version}"
        shutil.copytree(self.release, served)
        content = (served / "compose.yaml").read_bytes()
        changed = _with_version(content.decode(), version).encode()
        (served / "compose.yaml").write_bytes(changed)
        self.newer = served / "install.sh"
        self.newer.write_text(self.newer.read_text().replace("version='1.2.0'", f"version='{version}'"))
        sums = (served / "SHA256SUMS").read_text()
        old, new = (_sha256(value) for value in (content, changed))
        assert old in sums
        (served / "SHA256SUMS").write_text(sums.replace(old, new))
        return changed

    def write(self, files: dict[str, str]) -> None:
        """Puts files into the home folder."""
        for name, content in files.items():
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            (self.home / name).write_text(content)

    def start(self, *args: str, shell: str = "sh", sha_tool: str = "sha256sum", **options: Any) -> dict[str, Any]:
        """What starts the script in the home folder, for subprocess.run or Popen."""
        if not (self.programs / sha_tool).exists():
            pytest.skip(f"this machine has no {sha_tool}")
        if not (self.bin / sha_tool).exists():
            (self.bin / sha_tool).hardlink_to(self.programs / sha_tool)
        for name in self.state["missing"]:
            (self.bin / name).unlink(missing_ok=True)
        program = shutil.which(shell, path="/bin:/usr/bin")
        if not program:
            pytest.skip(f"this machine has no {shell}")
        (self.bin / "machine.json").write_text(json.dumps(self.state))
        env = {"PATH": str(self.bin), "HOME": str(self.home), "TMPDIR": str(self.root / "tmp")}
        return {
            "args": [program, *args],
            "cwd": self.home,
            "env": env | options.pop("env", {}),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            **options,
        }

    def install(self, *args: str, piped: bool = False, **options: Any) -> subprocess.CompletedProcess[str]:
        """Runs the script without a terminal, as a file or like `curl ... | sh -s -- ARGS`."""
        words = ["-s", "--", *args] if piped else [str(self.script), *args]
        source = {"input": self.script.read_text()} if piped else {"stdin": subprocess.DEVNULL}
        # A new session has no /dev/tty, even when a developer runs the tests in one.
        call = self.start(*words, start_new_session=True, **source, **options)
        result = subprocess.run(**call, check=False, timeout=TIMEOUT)
        self.check(result)
        return result

    def check(self, result: subprocess.CompletedProcess[str]) -> None:
        """What has to be true after every run, whatever its result: criteria 5, 7 and 9, and no temporary files."""
        assert self.log("problems") == []
        assert "sudo" not in [call[0] for call in self.log("calls")]
        destructive = {"down", "rm", "kill", "prune", "remove", "--volumes", "--renew-anon-volumes", "-V"}
        assert [call for call in self.log("calls") if call[0] == "docker" and destructive & set(call)] == []
        assert list((self.root / "tmp").iterdir()) == []
        files = [*self.home.rglob("secrets/*"), *self.home.glob("*.key")]
        tools = self.bin / "tools.log"
        arguments = json.dumps(self.log("calls")) + (tools.read_text() if tools.is_file() else "")
        for file in files:
            if file.is_file() and os.access(file, os.R_OK) and (value := file.read_text().strip()):
                assert value not in result.stdout + result.stderr, f"{file.name} was printed"
                assert value not in arguments, f"{file.name} was an argument"

    def log(self, name: str) -> list[Any]:
        file = self.bin / f"{name}.log"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.is_file() else []

    def started(self) -> list[dict[str, Any]]:
        """The calls of `docker compose` that download or start something."""
        return [call for call in self.log("compose") if call["command"] in ("pull", "up", "create", "start", "run")]

    def files(self) -> dict[str, bytes | None]:
        """Everything in the home folder."""
        paths = sorted(self.home.rglob("*"))
        return {str(path.relative_to(self.home)): path.read_bytes() if path.is_file() else None for path in paths}

    def stored(self) -> dict[str, bytes]:
        """Everything that Docker keeps: which services run, the databases and the images."""
        folder = self.bin / "daemon"
        files = [*folder.glob("*.json"), *folder.glob("databases/*"), *folder.glob("accounts/*")]
        return {str(file.relative_to(folder)): file.read_bytes() for file in files}

    def running(self) -> dict[str, str]:
        """The version of each service that runs."""
        made = json.loads(self.stored().get("containers.json", b"{}"))
        return {name: container["version"] for name, container in made.items() if container["running"]}

    def data(self) -> tuple[set[str], set[str]]:
        """The rows in Postgres, and the users in the auth database."""
        rows = json.loads(self.stored()["databases/lang3s"])["rows"]
        return set(rows), _users(self.bin / "daemon" / "accounts" / "auth.db")

    def forget(self) -> None:
        """Empties the logs."""
        for log in self.bin.glob("*.log"):
            log.unlink()

    def backups(self) -> list[Path]:
        """The folders that look like a complete backup of 1.2.0, oldest first. A number may follow the version."""
        name = r"\d{4}-?\d\d.*-1\.2\.0([-._]\d+)?"
        folder = self.folder / "backups"
        found = [path for path in folder.iterdir() if re.fullmatch(name, path.name)] if folder.is_dir() else []
        return sorted(found, key=lambda path: path.stat().st_ctime_ns)

    def files_except_backups(self) -> dict[str, bytes | None]:
        backups = str((self.folder / "backups").relative_to(self.home))
        return {name: content for name, content in self.files().items() if not name.startswith(backups)}

    def secret(self, name: str) -> str:
        return (self.folder / "secrets" / name).read_text()

    def assert_refuses(self, *args: str, **options: Any) -> str:
        """Checks that the script does nothing but say why, and returns what it says."""
        before = self.files(), self.stored()
        result = self.install(*args, **options)
        assert result.returncode != 0, result.stdout
        assert result.stderr.strip()
        assert (self.files(), self.stored()) == before
        assert (self.log("downloads"), self.started()) == ([], [])
        return result.stdout + result.stderr

    def assert_installs(self, *args: str, **options: Any) -> str:
        """Checks that the script starts Lang3s, and returns what it prints."""
        result = self.install(*args, **options)
        assert result.returncode == 0, result.stderr
        assert [call["command"] for call in self.started()] == ["pull", "up"]
        return result.stdout


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _with_version(compose: str, version: str) -> str:
    changed, count = re.subn(r"(lang3s-(?:backend|frontend|postgres)):1\.2\.0$", rf"\1:{version}", compose, flags=re.M)
    assert count == 3
    return changed


def _users(database: Path) -> set[str]:
    """The users in an SQLite file and the files next to it. Reads a copy, because reading changes the files."""
    with tempfile.TemporaryDirectory() as folder:
        for file in database.parent.glob(f"{database.name}*"):
            shutil.copy(file, folder)
        with contextlib.closing(sqlite3.connect(Path(folder, database.name))) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            return {email for (email,) in connection.execute("SELECT email FROM user")}


@pytest.fixture
def machine(tmp_path: Path, release: Path, programs: Path) -> Machine:
    return Machine(tmp_path, release, programs)


@pytest.fixture
def installed(machine: Machine) -> Machine:
    """A machine on which 1.2.0 runs, and 1.3.0 is the latest release."""
    if not shutil.which("node") or not (PACKAGES / "better-sqlite3").is_dir():
        pytest.skip("needs node and frontend/node_modules (run pnpm install in frontend)")
    machine.assert_installs()
    assert machine.running() == dict.fromkeys(SERVICES, "1.2.0")
    machine.serve("1.3.0")
    machine.script = machine.newer
    machine.forget()
    return machine


def _settings(folder: Path) -> dict[str, str]:
    """The settings in .env. The default ports may be missing."""
    file = folder / ".env"
    lines = file.read_text().splitlines() if file.is_file() else []
    pairs = [line.partition("=") for line in lines if line.strip() and not line.startswith("#")]
    defaults = {"LANG3S_HTTP_PORT": "80", "LANG3S_HTTPS_PORT": "443"}
    return defaults | {name: value.strip("'\"") for name, _, value in pairs}


def _addresses(output: str) -> set[str]:
    found = {address.rstrip("./") for address in re.findall(r"https?://[^\s,;)'\"]+", output)}
    return {address for address in found if "github.com" not in address}


# --- Criterion 1: one command ---


@pytest.mark.parametrize(
    ("shell", "piped", "sha_tool"),
    [("sh", False, "sha256sum"), ("sh", True, "shasum"), ("dash", False, "sha256sum"), ("dash", True, "sha256sum")],
)
def test_installs_and_starts_its_own_release(machine: Machine, shell: str, piped: bool, sha_tool: str):
    output = machine.assert_installs(shell=shell, piped=piped, sha_tool=sha_tool)

    assert (machine.folder / "compose.yaml").read_bytes() == (machine.release / "compose.yaml").read_bytes()
    names = ("SHA256SUMS", "compose.yaml")
    assert sorted(machine.log("downloads")) == [f"{DOWNLOADS}/v1.2.0/{name}" for name in names]
    for call in machine.started():
        assert (call["file"], call["found"]) == (str((machine.folder / "compose.yaml").resolve()), True)
    up = machine.started()[-1]
    assert "--wait" in up["options"]
    assert set(up["secrets"]) == SECRETS
    assert _addresses(output) == {"http://localhost", f"http://{LAN}"}
    assert "secrets/ADMIN_PASSPHRASE" in output


@pytest.mark.parametrize(("version", "tag"), [("1.3.0", "1.3.0"), ("v1.3.0", "1.3.0"), ("1.3.0-rc.1", "1.3.0-rc.1")])
def test_installs_the_chosen_version_into_the_chosen_folder(machine: Machine, version: str, tag: str):
    compose = machine.serve(tag)

    machine.assert_installs("my folder", "--version", version)

    assert (machine.home / "my folder" / "compose.yaml").read_bytes() == compose
    assert {url.rpartition("/")[0] for url in machine.log("downloads")} == {f"{DOWNLOADS}/v{tag}"}
    assert {path.name for path in machine.home.iterdir()} == {"my folder"}


@pytest.mark.parametrize(
    ("name", "content"),
    [
        pytest.param(".env", "LANG3S_HTTP_PORT=8080\n", id="settings"),
        pytest.param("compose.yaml", "name: mine\n", id="another program"),
        pytest.param("compose.yaml", (REPO / "docker" / "compose.yaml").read_text(), id="source checkout"),
        pytest.param("compose.yaml", "services:\n  a:\n    image: ghcr.io/x/lang3s-backend:latest\n", id="no version"),
    ],
)
def test_does_not_replace_files_that_no_release_made(machine: Machine, name: str, content: str):
    machine.write({f"lang3s/{name}": content})
    machine.assert_refuses()


def test_the_source_of_the_script_installs_nothing(machine: Machine):
    machine.script = REPO / "docker" / "install.sh"
    machine.assert_refuses()


@pytest.mark.parametrize(
    "args",
    [
        *(["--version", value] for value in ("", "latest", "1.2", "v", "1.3.0/../../x", "1.3.0 ", "1.3.0\n")),
        *(
            [option, value]
            for option in ("--address", "--domain")
            for value in ("", "http://nas", "nas:8080", "nas/", "a b", "a,b", 'a"b', "$(id)", "nas\nAGENT_MODEL=x")
        ),
        *(["--http-port", value] for value in ("", "0", "65536", "-1", "http", "80 80", "80\n", "9" * 20)),
        ["--https-port", "65536"],
        ["--http-port", "8443", "--https-port", "8443"],
        ["--http-port", "443"],
        ["--https-port", "80"],
        ["--http-port=8080"],
        *(
            ["--llm-url", value]
            for value in ("", "nas/v1", "ftp://nas/v1", "http://", "http://a b", "http://nas/$HOME", 'http://nas/"')
        ),
        ["--llm-url", "http://nas/v1\nLANG3S_DOMAIN=x"],
        *(["--llm-url", "http://nas/v1", "--llm-model", value] for value in ("a b", "a$b", "a'b", "a\nb")),
        ["--llm-model", "llama3.2:3b"],
        ["--domain"],
        ["--domain", "--http-port", "8080"],
        ["one", "two"],
        ["--unknown", "x"],
        [""],
    ],
    ids=repr,
)
def test_refuses_wrong_options(machine: Machine, args: list[str]):
    machine.assert_refuses(*args)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434/v1",
        "http://localhost./v1",
        "https://LOCALHOST/v1",
        "http://127.0.0.1:1234",
        "http://0.0.0.0:11434/v1",
        "http://[::1]:11434/v1",
        "http://[0:0:0:0:0:0:0:1]:11434/v1",
    ],
)
def test_refuses_an_llm_address_that_would_be_the_container(machine: Machine, url: str):
    assert "host.docker.internal" in machine.assert_refuses("--llm-url", url)


# --- Criterion 2: checks before any change ---

NO_DOCKER = {"missing": ["docker"]}
PROBLEMS = [
    pytest.param(NO_DOCKER, [r"docker"], id="no docker"),
    pytest.param({"missing": SHA_TOOLS}, [r"\bsha256sum\b"], id="no program for checksums"),
    pytest.param(
        {"missing": ["docker", "curl", *SHA_TOOLS]}, [r"docker", r"\bcurl\b", r"\bsha256sum\b"], id="no programs"
    ),
    pytest.param({"compose": None}, [r"compose"], id="no compose"),
    pytest.param({"daemon": False}, [r"daemon|running|connect|reach"], id="no daemon"),
    *(pytest.param({"engine": version}, [r"\b25\b"], id=f"engine {version}") for version in ("24.0.9", "9.0.0")),
    *(pytest.param({"compose": version}, [r"2\.24"], id=f"compose {version}") for version in ("2.23.3", "2.9.0")),
    pytest.param({"compose": "1.29.2"}, [r"2\.24"], id="compose 1"),
    pytest.param({"disks": {"/": 14}}, [r"\b15\b"], id="disk"),
    *(pytest.param({"busy": {"80": code}}, [r"\b80\b"], id=f"port 80, curl {code}") for code in (0, 28, 52)),
    pytest.param({"busy": {"443": 56}}, [r"\b443\b"], id="port 443"),
    pytest.param(
        {"engine": "24.0.9", "compose": "2.23.3", "disks": {"/": 14}, "busy": {"80": 0, "443": 52}},
        [r"\b25\b", r"2\.24", r"\b15\b", r"\b80\b", r"\b443\b"],
        id="everything too old, full or in use",
    ),
    pytest.param(
        NO_DOCKER | {"disks": {"/": 14}, "busy": {"80": 0}}, [r"docker", r"\b15\b", r"\b80\b"], id="no docker and more"
    ),
]


@pytest.mark.parametrize(("state", "messages"), PROBLEMS)
def test_names_every_problem_before_it_changes_anything(machine: Machine, state: dict[str, Any], messages: list[str]):
    machine.state.update(state)

    output = machine.assert_refuses()

    assert [message for message in messages if not re.search(message, output, re.IGNORECASE)] == []


@pytest.mark.parametrize(
    "state",
    [
        *({"engine": version} for version in ("25.0.0", "27.5.1+dfsg", "100.0.0-rc.1")),
        *({"compose": version} for version in ("2.24.0", "v2.24.0", "2.24.0-desktop.1", "5.0.1", "2.100.0")),
        {"disks": {"/": 17}},
    ],
    ids=str,
)
def test_accepts_a_machine_that_is_just_good_enough(machine: Machine, state: dict[str, Any]):
    machine.state.update(state)
    machine.assert_installs()


@pytest.mark.parametrize("full", ["docker", "home"])
@pytest.mark.parametrize("on_host", [True, False])
def test_checks_the_disk_that_docker_uses(machine: Machine, full: str, on_host: bool):
    """Without the folder of Docker on this machine, that of the user stands for it."""
    folders = {"docker": machine.root / "docker", "home": machine.home}
    if on_host:
        folders["docker"].mkdir()
    machine.state["docker_root"] = str(folders["docker"])
    machine.state["disks"] = {"/": 1} | {str(path): 5 if name == full else 50 for name, path in folders.items()}

    if full == ("docker" if on_host else "home"):
        machine.assert_refuses()
    else:
        machine.assert_installs()


def test_checks_only_the_ports_that_it_uses(machine: Machine):
    """Also behind a proxy, which would answer for every port."""
    machine.state["busy"] = {"80": 0, "443": 0, "8443": 52}
    proxy = {"http_proxy": "http://proxy.example.com:3128"}

    output = machine.assert_refuses("--http-port", "8080", "--https-port", "8443", env=proxy)
    assert re.search(r"\b8443\b", output) and not re.search(r"\b(80|443|8080)\b", output)

    machine.assert_installs("--http-port", "8080", "--https-port", "9443", env=proxy)


# --- Criterion 3: checksums ---


@pytest.mark.parametrize(
    ("file", "content"),
    [
        pytest.param("compose.yaml", None, id="no compose.yaml"),
        pytest.param("SHA256SUMS", None, id="no SHA256SUMS"),
        pytest.param("compose.yaml", "services: {}\n", id="another compose.yaml"),
        pytest.param("SHA256SUMS", f"{'0' * 64}  install.sh\n", id="compose.yaml not in SHA256SUMS"),
    ],
)
@pytest.mark.parametrize("sha_tool", ["sha256sum", "shasum"])
def test_starts_nothing_that_was_not_checked(machine: Machine, sha_tool: str, file: str, content: str | None):
    served = machine.bin / "served" / "v1.2.0" / file
    served.unlink()
    if content is not None:
        served.write_text(content)

    result = machine.install(sha_tool=sha_tool)

    assert result.returncode != 0
    assert machine.log("downloads")
    assert not (machine.folder / "compose.yaml").exists()
    assert not machine.started()


def test_does_not_follow_a_download_to_an_address_without_https(machine: Machine):
    """Whoever changes the files on the way can also change their checksums."""
    machine.state["redirect"] = "http"

    assert machine.install().returncode != 0
    assert machine.log("downloads")
    assert (machine.files(), machine.started()) == ({}, [])


# --- Criteria 4 and 5: secrets ---


def _database_password(url: str) -> str:
    parts = urlsplit(url.strip())
    assert (parts.scheme, parts.username, parts.hostname, parts.port, parts.path) == (
        "postgresql",
        "postgres",
        "database",
        5432,
        "/lang3s",
    )
    return unquote(parts.password or "")


@pytest.mark.parametrize("umask", [0o077, 0o000], ids=oct)
def test_generates_private_random_secrets(tmp_path: Path, release: Path, programs: Path, umask: int):
    machines = [Machine(tmp_path / name, release, programs) for name in ("first", "second")]
    values: list[str] = []
    for machine in machines:
        machine.assert_installs(umask=umask)

        folder = machine.folder / "secrets"
        assert {file.name: oct(stat.S_IMODE(file.stat().st_mode)) for file in folder.iterdir()} == dict.fromkeys(
            SECRETS, "0o644"
        )
        assert oct(stat.S_IMODE(folder.stat().st_mode)) == "0o700"
        assert _database_password(machine.secret("DATABASE_URL")) == machine.secret("POSTGRES_PASSWORD").strip()
        assert machine.secret("AGENT_API_KEY").strip() == ""
        values += [machine.secret(name).strip() for name in RANDOM_SECRETS]

    assert [value for value in values if not re.fullmatch(r"[0-9a-f]{64,}", value)] == []
    assert len(set(values)) == len(values)


def test_keeps_existing_secrets_and_adds_the_missing_ones(machine: Machine):
    old = {"POSTGRES_PASSWORD": "old-password\n", "SYSTEM_KEY": " old system key", "AGENT_API_KEY": "sk-old\n"}
    machine.write({f"lang3s/secrets/{name}": value for name, value in old.items()} | {"new.key": "sk-new\n"})
    folder = machine.folder / "secrets"
    folder.chmod(0o755)
    (folder / "SYSTEM_KEY").chmod(0o600)

    machine.assert_installs("--llm-url", "http://nas/v1", "--llm-key-file", "new.key")

    assert {name: machine.secret(name) for name in old} == old
    assert _database_password(machine.secret("DATABASE_URL")) == "old-password"
    assert {file.name for file in folder.iterdir()} == SECRETS
    assert re.fullmatch(r"[0-9a-f]{64,}", machine.secret("BETTER_AUTH_SECRET").strip())
    modes = {oct(stat.S_IMODE(path.stat().st_mode)) for path in folder.iterdir()}
    assert (oct(stat.S_IMODE(folder.stat().st_mode)), modes) == ("0o700", {"0o644"})


def test_a_password_that_does_not_fit_into_an_address_is_encoded_or_refused(machine: Machine):
    """Used as it is, it would name another server, and Lang3s would never become healthy."""
    machine.write({"lang3s/secrets/POSTGRES_PASSWORD": "p@ss/w:rd%41"})
    before = machine.files()

    result = machine.install()

    if result.returncode == 0:
        assert _database_password(machine.secret("DATABASE_URL")) == "p@ss/w:rd%41"
    else:
        assert "POSTGRES_PASSWORD" in result.stderr
        assert (machine.files(), machine.started()) == (before, [])


def test_refuses_a_database_url_without_its_password(machine: Machine):
    machine.write({"lang3s/secrets/DATABASE_URL": "postgresql://postgres:old-password@database:5432/lang3s"})
    assert "POSTGRES_PASSWORD" in machine.assert_refuses()


@pytest.mark.parametrize(
    ("volume", "has_password", "installs"),
    [
        ("lang3s-app_database", False, False),
        ("lang3s-app_database", True, True),
        ("my-lang3s-app_database-copy", False, True),
    ],
)
def test_never_makes_a_new_password_for_an_existing_database(
    machine: Machine, volume: str, has_password: bool, installs: bool
):
    machine.state["volumes"] = ["other", volume]
    machine.write({"lang3s/secrets/SYSTEM_KEY": "old-system-key"})
    if has_password:
        machine.write({"lang3s/secrets/POSTGRES_PASSWORD": "old-password"})

    if installs:
        machine.assert_installs()
    else:
        machine.assert_refuses()


# --- Criterion 6: addresses ---


@pytest.mark.parametrize(
    ("args", "settings", "addresses"),
    [
        pytest.param(["--address", "nas.local"], {"LANG3S_EXTRA_ADDRESS": "nas.local"}, {"http://nas.local"}),
        pytest.param(
            ["--domain", "lang3s.example.com"],
            {"LANG3S_DOMAIN": "lang3s.example.com"},
            {"https://lang3s.example.com"},
        ),
        pytest.param(
            ["--llm-url", "http://host.docker.internal:11434/v1", "--llm-model", "library/llama3.2:3b"],
            {"AGENT_BASE_URL": "http://host.docker.internal:11434/v1", "AGENT_MODEL": "library/llama3.2:3b"},
            set(),
        ),
    ],
    ids=lambda value: value[0] if isinstance(value, list) else "",
)
def test_writes_the_options_to_the_settings(
    machine: Machine, args: list[str], settings: dict[str, str], addresses: set[str]
):
    output = machine.assert_installs(*args)

    ports = {"LANG3S_HTTP_PORT": "80", "LANG3S_HTTPS_PORT": "443"}
    assert _settings(machine.folder) == {"LANG3S_LAN_ADDRESS": LAN} | ports | settings
    printed = _addresses(output) - {settings.get("AGENT_BASE_URL")}
    assert printed == {"http://localhost", f"http://{LAN}"} | addresses


def test_all_addresses_on_other_ports(machine: Machine):
    ports = ["--http-port", "8080", "--https-port", "8443"]

    output = machine.assert_installs(*ports, "lang3s", "--address", "10.8.0.1", "--domain", "lang3s.example.com")

    assert _settings(machine.folder) == {
        "LANG3S_LAN_ADDRESS": LAN,
        "LANG3S_EXTRA_ADDRESS": "10.8.0.1",
        "LANG3S_DOMAIN": "lang3s.example.com",
        "LANG3S_HTTP_PORT": "8080",
        "LANG3S_HTTPS_PORT": "8443",
    }
    http = {f"http://{host}:8080" for host in ("localhost", LAN, "10.8.0.1")}
    assert _addresses(output) == http | {"https://lang3s.example.com:8443"}


MAC = {"system": "Darwin", "missing": ["ip"]}


@pytest.mark.parametrize(
    ("state", "address"),
    [
        pytest.param({"ip": "1.1.1.1 dev wlan0 src 10.0.0.7 uid 0\n"}, "10.0.0.7", id="linux without a router"),
        pytest.param({"ip": ""}, None, id="linux without a network"),
        pytest.param({"missing": ["ip"]}, None, id="linux without ip"),
        pytest.param(MAC, LAN, id="mac"),
        pytest.param(MAC | {"route": ""}, None, id="mac without a network"),
        pytest.param(MAC | {"ipconfig": {"en1": "10.0.0.7"}}, None, id="mac without an address"),
    ],
)
def test_detects_the_address_in_the_local_network(machine: Machine, state: dict[str, Any], address: str | None):
    machine.state.update(state)

    output = machine.assert_installs()

    assert _settings(machine.folder).get("LANG3S_LAN_ADDRESS") == address
    assert _addresses(output) == {"http://localhost"} | ({f"http://{address}"} if address else set())


OTHER_VARIABLES = {
    "COMPOSE_PROJECT_NAME": "other",
    "COMPOSE_FILE": "/other/compose.yaml",
    "COMPOSE_ENV_FILES": "/other/.env",
    "COMPOSE_PROFILES": "other",
    "LANG3S_DOMAIN": "other.example.com",
    "LANG3S_LAN_ADDRESS": "10.9.9.9",
    "LANG3S_HTTP_PORT": "9999",
    "LANG3S_VERSION": "0.0.1",
    "AGENT_BASE_URL": "http://other/v1",
}


def test_variables_of_the_user_change_nothing(machine: Machine):
    """Compose prefers them to the .env file, so the next start without them would run something else."""
    machine.assert_installs(env=OTHER_VARIABLES)

    expected = {"LANG3S_LAN_ADDRESS": LAN, "LANG3S_HTTP_PORT": "80", "LANG3S_HTTPS_PORT": "443"}
    assert _settings(machine.folder) == expected
    for call in machine.started():
        assert call["file"] == str((machine.folder / "compose.yaml").resolve())
        assert (call["project"], call["profiles"]) == ("lang3s-app", "")
        assert expected | call["settings"] == expected


# --- Criteria 7 and 8: the key of the LLM, with and without a terminal ---

LLM = ["--llm-url", "http://nas/v1"]


def test_reads_the_key_from_a_file(machine: Machine):
    machine.write({"my llm.key": "sk-from-file\n"})
    machine.assert_installs(*LLM, "--llm-key-file", "my llm.key")
    assert machine.secret("AGENT_API_KEY") == "sk-from-file"


def test_without_a_terminal_it_does_not_ask_for_the_key(machine: Machine):
    machine.assert_installs(*LLM)
    assert machine.secret("AGENT_API_KEY").strip() == ""


@pytest.mark.parametrize(
    ("args", "content", "mode"),
    [
        pytest.param([*LLM, "--llm-key-file", "missing.key"], "sk-from-file", 0o644, id="missing"),
        pytest.param([*LLM, "--llm-key-file", "."], "sk-from-file", 0o644, id="folder"),
        pytest.param([*LLM, "--llm-key-file", "llm.key"], "sk-from-file", 0o000, id="unreadable"),
        pytest.param([*LLM, "--llm-key-file", "llm.key"], "", 0o644, id="empty"),
        pytest.param([*LLM, "--llm-key-file", "llm.key"], "sk-from-file\r\n", 0o644, id="line ending of Windows"),
        pytest.param(["--llm-key-file", "llm.key"], "sk-from-file", 0o644, id="no address"),
    ],
)
def test_refuses_a_key_file_that_it_cannot_use(machine: Machine, args: list[str], content: str, mode: int):
    if mode == 0 and os.geteuid() == 0:
        pytest.skip("root can read every file")
    machine.write({"llm.key": content})
    before = machine.files()
    (machine.home / "llm.key").chmod(mode)

    result = machine.install(*args)

    (machine.home / "llm.key").chmod(0o644)
    assert result.returncode != 0
    assert (machine.files(), machine.log("downloads"), machine.started()) == (before, [], [])


@pytest.mark.parametrize("args", [["--llm-key=sk-secret"], ["--llm-key", "sk-secret"]], ids=" ".join)
def test_refuses_a_key_as_an_argument_without_printing_it(machine: Machine, args: list[str]):
    assert "sk-secret" not in machine.assert_refuses(*LLM, *args)


# Stays in front of the terminal, so that its settings can be read after the script has ended.
TERMINAL = 'trap : INT; "$@"; code=$?; stty -a < /dev/tty > "$HOME/../terminal"; exit "$code"'


def _echoes(terminal: int) -> bool:
    return bool(termios.tcgetattr(terminal)[3] & termios.ECHO)


def _install_at_terminal(
    machine: Machine, *args: str, typed: str | None, hidden: bool = True
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Runs the script like `curl ... | sh` in a terminal. Types when it is asked, or never.

    It is asked once the terminal does not echo, or, if the answer is not hidden, once it shows something.

    Also returns what the terminal shows. The standard output is not part of that.
    """
    master, slave = os.openpty()
    shown: list[bytes] = []

    def attach() -> None:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    def watch() -> None:
        # All the time, because on macOS a process does not end before its terminal has shown everything.
        with contextlib.suppress(OSError):  # Linux: every program has closed the terminal.
            while data := os.read(master, 4096):
                shown.append(data)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    asked = False
    with machine.script.open() as script:
        call = machine.start("-c", TERMINAL, "sh", "sh", "-s", "--", *args, stdin=script, preexec_fn=attach)
        with subprocess.Popen(**call) as process:
            try:
                deadline = time.monotonic() + TIMEOUT
                while typed is not None and not asked and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                    asked = not _echoes(master) if hidden else bool(b"".join(shown).strip())
                if typed is not None and asked:
                    os.write(master, typed.encode())
                stdout, stderr = process.communicate(timeout=TIMEOUT)
            finally:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                os.close(slave)
                watcher.join(TIMEOUT)
                os.close(master)
    assert typed is None or asked, f"never asked at the terminal: {stderr}"
    result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    machine.check(result)
    return result, b"".join(shown).decode()


def _terminal_echoes(machine: Machine) -> bool:
    return "echo" in re.split(r"[\s;]+", (machine.root / "terminal").read_text())


@pytest.mark.parametrize("typed", ["sk-typed", ""], ids=["a key", "only enter"])
def test_asks_for_the_key_without_showing_it(machine: Machine, typed: str):
    result, shown = _install_at_terminal(machine, *LLM, typed=f"{typed}\n")

    assert result.returncode == 0, result.stderr
    assert machine.secret("AGENT_API_KEY").strip() == typed
    assert (shown + result.stderr).strip(), "it has to say what it waits for"
    assert not typed or typed not in shown
    assert _terminal_echoes(machine)
    assert [call["command"] for call in machine.started()] == ["pull", "up"]


def test_stopping_at_the_prompt_restores_the_terminal(machine: Machine):
    result, _ = _install_at_terminal(machine, *LLM, typed="\x03")

    assert result.returncode != 0
    assert _terminal_echoes(machine)
    assert not machine.started()


def test_refuses_a_wrong_key_without_showing_it(machine: Machine):
    result, shown = _install_at_terminal(machine, *LLM, typed="sk typed\n")

    assert result.returncode != 0
    assert result.stderr.strip()
    assert "typed" not in shown + result.stdout + result.stderr
    assert _terminal_echoes(machine)
    assert (machine.files(), machine.log("downloads"), machine.started()) == ({}, [], [])


@pytest.mark.parametrize("typed", ["sk-typed\n", "\x03"], ids=["a key", "ctrl-c"])
def test_leaves_no_temporary_files_when_the_terminal_cannot_be_restored(machine: Machine, typed: str):
    """As when it was closed."""
    stty = (machine.bin / "stty").read_text()
    (machine.bin / "stty").unlink()  # The other tests share the file.
    check = 'case "$*" in -g | -a | -echo) ;; *) echo "stty: Input/output error" >&2; exit 1 ;; esac\n'
    (machine.bin / "stty").write_text(stty.replace("\n", f"\n{check}", 1))
    (machine.bin / "stty").chmod(0o755)

    _install_at_terminal(machine, *LLM, typed=typed)

    # Machine.check looks for the files.
    assert not _terminal_echoes(machine), "the terminal was restored in another way than this test expects"


@pytest.mark.parametrize("args", [[], [*LLM, "--llm-key-file", "llm.key"]], ids=["no address", "key file"])
def test_asks_nothing_else_at_a_terminal(machine: Machine, args: list[str]):
    machine.write({"llm.key": "sk-from-file"})

    result, _ = _install_at_terminal(machine, *args, typed=None)

    assert result.returncode == 0, result.stderr
    assert machine.started()


# --- Criterion 9: a download that was cut off ---


@pytest.mark.parametrize("shell", ["sh", "dash"])
def test_a_script_that_was_cut_off_runs_nothing(machine: Machine, shell: str):
    script = machine.script.read_bytes()
    # Without only the final line break, the script is complete.
    size = len(script.rstrip())
    cuts = {*range(max(size - 150, 0), size), *range(0, size, max(size // 60, 1))}
    call = machine.start("-s", "--", "chosen", "--http-port", "8080", shell=shell, start_new_session=True, text=False)

    ran = []
    for cut in sorted(cuts):
        subprocess.run(**call, input=script[:cut], check=False, timeout=TIMEOUT)
        if machine.files() or machine.log("calls") or (machine.bin / "tools.log").exists():
            ran.append(script[:cut][-40:])
            break

    assert ran == []


# --- Criterion 10: Lang3s does not start ---


@pytest.mark.parametrize("command", ["pull", "up"])
def test_says_how_to_see_the_logs_and_go_on_when_lang3s_does_not_start(machine: Machine, command: str):
    machine.state["fails"] = command

    result = machine.install()

    assert result.returncode == 1
    assert machine.started()[-1]["command"] == command
    output = result.stdout + result.stderr
    assert re.search(r"docker compose\b.*\blogs\b", output)
    # Running the script again would be refused, because the folder has a compose.yaml now.
    assert re.search(r"docker compose\b.*\bup\b.*--wait\b", output)
    assert not _addresses(result.stdout), "nothing answers there"


# --- Story 192: upgrade with a backup ---

STAGES = ("pg_dump", "pg_dump empty", "auth")  # What can fail in a backup.


def _file(backup: Path, start: bytes) -> Path:
    """The only file in a backup that starts like this. The story leaves the names open."""
    found = [path for path in backup.rglob("*") if path.is_file() and path.read_bytes().startswith(start)]
    assert len(found) == 1, sorted(backup.rglob("*"))
    return found[0]


def _dump(backup: Path) -> Path:
    return _file(backup, b"PGDMP")  # The custom format of pg_dump.


def _mode(path: Path) -> str:
    return oct(stat.S_IMODE(path.stat().st_mode))


def _restore_command(output: str) -> list[str]:
    """The arguments of the script in the command that the output names."""
    [line] = [line for line in output.replace("\\\n", " ").splitlines() if "--restore" in line]
    words = shlex.split(line)
    start = max(number for number, word in enumerate(words) if word == "--" or word.endswith("install.sh"))
    return [word for word in words[start + 1 :] if word != "--yes"]


def _upgrade(machine: Machine) -> Path:
    """Upgrades from 1.2.0 to 1.3.0, and returns the new backup."""
    before = machine.backups()
    result = machine.install()
    assert result.returncode == 0, result.stderr
    assert not re.search("No such file|(can't|cannot) (open|read)", result.stderr)
    lan = {f"http://{LAN}"} if "LANG3S_LAN_ADDRESS" in _settings(machine.folder) else set()
    assert _addresses(result.stdout) == {"http://localhost"} | lan
    [backup] = set(machine.backups()) - set(before)
    machine.forget()
    return backup


@pytest.mark.parametrize(("shell", "umask", "as_path"), [("sh", 0o000, False), ("dash", 0o077, True)])
def test_upgrades_with_a_backup_and_restores_it(installed: Machine, shell: str, umask: int, as_path: bool):
    """The stand-in for Docker adds rows and a user while the services stop. The backup has to include them."""
    files, compose = installed.files(), (installed.folder / "compose.yaml").read_bytes()
    options: dict[str, Any] = {"shell": shell, "umask": umask, "env": OTHER_VARIABLES}

    result = installed.install(**options)

    assert result.returncode == 0, result.stderr
    assert "1.2.0" in result.stdout and "1.3.0" in result.stdout
    assert _addresses(result.stdout) == {"http://localhost", f"http://{LAN}"}
    assert installed.running() == dict.fromkeys(SERVICES, "1.3.0")
    new_compose = (installed.bin / "served" / "v1.3.0" / "compose.yaml").read_bytes()
    assert installed.files_except_backups() == files | {"lang3s/compose.yaml": new_compose}
    # In this order: download, stop, back up, start.
    events = installed.log("events")
    stops = [number for number, event in enumerate(events) if event.startswith("stop ")]
    starts = [number for number, event in enumerate(events) if event.startswith("start ") and "1.3.0" in event]
    assert events.index("pull 1.3.0") < min(stops) < events.index("pg_dump") < min(starts)

    [backup] = installed.backups()
    assert backup.name in result.stdout
    assert re.search(r"\d\s?([KMGT]i?B?|bytes)\b", result.stdout), "the size of the backup"
    assert (_mode(backup.parent), _mode(backup)) == ("0o700", "0o700")
    rows, users = {"annotation 1.2.0", "api 1.2.0"}, {"1.2.0@example.com"}
    assert set(json.loads(_dump(backup).read_bytes()[5:-3])["rows"]) == rows
    assert _users(_file(backup, b"SQLite format 3\0")) == users
    [secrets] = [path for path in backup.rglob("secrets") if path.is_dir()]
    assert {file.name: file.read_text() for file in secrets.iterdir()} == {
        name: installed.secret(name) for name in SECRETS
    }
    assert [path.read_bytes() for path in backup.rglob("compose.yaml")] == [compose]
    assert [path.read_bytes() for path in backup.rglob(".env")] == [files["lang3s/.env"]]

    # Restoring undoes all changes since then.
    (installed.folder / ".env").write_text("LANG3S_DOMAIN=new.example.com\n")
    (installed.folder / "secrets" / "SYSTEM_KEY").write_text("a-newer-system-key")
    saved = {path: path.read_bytes() for path in backup.rglob("*") if path.is_file()}

    name = f"lang3s/backups/{backup.name}/" if as_path else backup.name
    result = installed.install("--restore", name, "--yes", **options)

    assert result.returncode == 0, result.stderr
    assert "1.2.0" in result.stdout
    assert _addresses(result.stdout) == {"http://localhost", f"http://{LAN}"}
    assert installed.running() == dict.fromkeys(SERVICES, "1.2.0")
    assert installed.data() == (rows, users)
    assert installed.files_except_backups() == files
    assert {path: path.read_bytes() for path in backup.rglob("*") if path.is_file()} == saved
    calls = installed.log("compose")
    assert {(call["project"], call["profiles"]) for call in calls} == {("lang3s-app", "")}
    assert [call for call in calls if {"0.0.1", "9999", "http://other/v1"} & set(call["settings"].values())] == []


def _stop(machine: Machine) -> None:
    (machine.bin / "daemon" / "containers.json").unlink()


def _remove_accounts(machine: Machine) -> None:
    for file in (machine.bin / "daemon" / "accounts").iterdir():
        file.unlink()
    _stop(machine)  # The frontend creates the file when it starts.


def _remove_secret(machine: Machine) -> None:
    (machine.folder / "secrets" / "AGENT_API_KEY").unlink()


def _remove_settings(machine: Machine) -> None:
    (machine.folder / ".env").unlink()


@pytest.mark.parametrize("change", [_stop, _remove_accounts, _remove_secret, _remove_settings])
def test_upgrades_an_incomplete_installation(installed: Machine, change: Callable[[Machine], None]):
    """One that is stopped, and those without an auth database, a secret that the new version needs, or a .env file."""
    change(installed)
    secrets = {file.name: file.read_text() for file in (installed.folder / "secrets").iterdir()}

    backup = _upgrade(installed)

    assert _dump(backup)
    assert installed.running() == dict.fromkeys(SERVICES, "1.3.0")
    kept = {name: installed.secret(name) for name in SECRETS}
    assert secrets.items() <= kept.items()


@pytest.mark.parametrize(
    ("old", "new", "result"),
    [
        ("1.2.0", "1.10.0", "newer"),
        ("1.2.0-rc.2", "1.2.0-rc.10", "newer"),
        ("1.4.0-rc.10", "1.4.0", "newer"),
        ("1.2.0-1", "1.2.0-alpha", "newer"),
        ("1.2.0-rc", "1.2.0-rc.1", "newer"),
        ("1.2.0", "v1.2.0", "same"),
        ("1.10.0", "1.9.9", "older"),
        ("1.2.0", "1.2.0-rc.2", "older"),
        ("1.2.0-rc.10", "1.2.0-rc.9", "older"),
        ("1.2.0-beta.1", "1.2.0-alpha.2", "older"),
        ("1.2.0-rc.1", "1.2.0-rc", "older"),
    ],
)
def test_compares_the_versions(machine: Machine, old: str, new: str, result: str):
    """The newer versions here do not exist, so the script stops when it tries to download them."""
    compose = _with_version((machine.release / "compose.yaml").read_text(), old)
    machine.write(
        {"lang3s/compose.yaml": compose, "lang3s/.env": "", "lang3s/secrets/POSTGRES_PASSWORD": "old-password"}
    )
    machine.write({"lang3s/secrets/DATABASE_URL": "postgresql://postgres:old-password@database:5432/lang3s"})
    if result == "older":
        output = machine.assert_refuses("--version", new)
        assert old in output and "--restore" in output
        return
    before = machine.files(), machine.stored()

    ran = machine.install("--version", new)

    assert (machine.files(), machine.stored()) == before
    assert bool(machine.log("downloads")) == (result == "newer")
    assert (ran.returncode == 0) == (result == "same")
    assert old in ran.stdout


@pytest.mark.parametrize(
    "args",
    [
        ["--address", "nas.local"],
        ["--domain", "lang3s.example.com"],
        ["--http-port", "80"],  # Also when it is the default.
        ["--https-port", "8443", "--version", "1.3.0"],
        ["--llm-url", "http://nas/v1"],
    ],
    ids=" ".join,
)
def test_an_upgrade_does_not_change_the_settings(installed: Machine, args: list[str]):
    assert ".env" in installed.assert_refuses(*args)


@pytest.mark.parametrize("state", [{"engine": "24.0.9"}, {"disks": {"/": 14}}], ids=str)
def test_checks_the_machine_before_an_upgrade(installed: Machine, state: dict[str, Any]):
    installed.state.update(state)
    installed.assert_refuses()


@pytest.mark.parametrize("cause", ["no compose.yaml", "another compose.yaml", "pull"])
def test_a_failed_download_leaves_the_old_version_running(installed: Machine, cause: str):
    before = installed.files(), installed.stored()
    served = installed.bin / "served" / "v1.3.0" / "compose.yaml"
    if cause == "pull":
        installed.state["fails"] = "pull 1.3.0"
    elif cause == "no compose.yaml":
        served.unlink()
    else:
        served.write_text("services: {}\n")

    result = installed.install()

    assert result.returncode == 1
    assert installed.log("downloads")
    assert (installed.files(), installed.stored()) == before
    assert [event for event in installed.log("events") if event != "pull 1.3.0"] == []


@pytest.mark.parametrize(
    ("free", "size", "fails", "code"),
    [
        pytest.param(3, 5_000_000_000, "", 1, id="too small"),
        pytest.param(3, 50_000_000, "", 0, id="large enough"),
        pytest.param(3, 50_000_000, "size", 1, id="unknown size"),
    ],
)
def test_checks_the_space_for_the_backup_before_it_stops_anything(
    installed: Machine, free: int, size: int, fails: str, code: int
):
    """On the disk of the folder, which is not the one of Docker here."""
    (installed.root / "docker").mkdir()
    installed.state |= {"docker_root": str(installed.root / "docker"), "database_size": size, "fails": fails}
    installed.state["disks"] = {"/": 50, str(installed.home): free}
    before = installed.files()

    result = installed.install()

    assert result.returncode == code, result.stderr
    if code:
        assert (installed.files_except_backups(), installed.backups()) == (before, [])
        assert installed.running() == dict.fromkeys(SERVICES, "1.2.0")
        assert [event for event in installed.log("events") if event.startswith("stop") or event == "pg_dump"] == []


def _assert_only_old_version(machine: Machine, before: dict[str, bytes | None]) -> None:
    """After a backup that failed. `before` has the files, with one earlier backup."""
    after = machine.files()
    assert before.items() <= after.items()
    assert machine.files_except_backups().keys() <= before.keys()
    assert machine.backups() == []
    assert machine.running() == dict.fromkeys(SERVICES, "1.2.0")
    assert not [event for event in machine.log("events") if event.startswith("start ") and "1.3.0" in event]
    # Nothing of the data is lost.
    assert machine.data() == ({"annotation 1.2.0", "api 1.2.0"}, {"1.2.0@example.com"})


EARLIER_BACKUP = {"lang3s/backups/2020-01-31-235959-1.1.0/database.dump": "an earlier backup"}


@pytest.mark.parametrize("fails", STAGES)
def test_a_failed_backup_starts_the_old_version_again(installed: Machine, fails: str):
    installed.write(EARLIER_BACKUP)
    installed.state["fails"] = fails
    before = installed.files()

    result = installed.install()

    assert result.returncode == 1
    assert result.stderr.strip()
    _assert_only_old_version(installed, before)


def test_a_failed_backup_leaves_a_stopped_installation_stopped(installed: Machine):
    _stop(installed)
    installed.state["fails"] = "pg_dump"
    files, data = installed.files(), installed.data()

    result = installed.install()

    assert result.returncode == 1
    assert "pg_dump" in installed.log("events")
    assert installed.running() == {}
    assert (installed.files_except_backups(), installed.backups(), installed.data()) == (files, [], data)


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
def test_stopping_the_script_during_the_backup_starts_the_old_version_again(installed: Machine, sent: signal.Signals):
    installed.write(EARLIER_BACKUP)
    installed.state["fails"] = "pg_dump hangs"
    before = installed.files()

    call = installed.start(str(installed.script), stdin=subprocess.DEVNULL, start_new_session=True)
    with subprocess.Popen(**call) as process:
        try:
            deadline = time.monotonic() + TIMEOUT
            while not (installed.bin / "hangs").exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (installed.bin / "hangs").exists(), "the backup did not start"
            # To all of its programs, like Ctrl-C.
            os.killpg(process.pid, sent)
            stdout, stderr = process.communicate(timeout=TIMEOUT)
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)

    installed.check(subprocess.CompletedProcess([], process.returncode, stdout, stderr))
    assert process.returncode != 0
    _assert_only_old_version(installed, before)


@pytest.mark.parametrize("fails", ["up 1.3.0", "database 1.3.0", "frontend 1.3.0"], ids=["api", "database", "frontend"])
def test_says_how_to_restore_when_the_new_version_does_not_start(machine: Machine, fails: str):
    """The command works as it is printed, also for a folder with a space and a quote."""
    machine.folder = machine.home / "david's lang3s"
    machine.assert_installs(machine.folder.name)
    machine.serve("1.3.0")
    machine.script = machine.newer
    files = machine.files()
    machine.state["fails"] = fails
    machine.forget()

    result = machine.install(machine.folder.name)

    assert result.returncode == 1
    assert not _addresses(result.stdout), "nothing answers there"
    output = result.stdout + result.stderr
    assert re.search(r"docker compose\b.*\blogs\b", output)
    # The migrations of the new version may have changed the database.
    events = machine.log("events")
    assert [event for event in events[events.index("pg_dump") :] if re.fullmatch(r"start .* 1\.2\.0", event)] == []
    [backup] = machine.backups()
    command = _restore_command(output)
    assert any(backup.name in word for word in command)

    # The folder names the new version now, so there is nothing to upgrade, but Lang3s may still not run.
    before = machine.files(), machine.stored()
    machine.forget()
    result = machine.install(machine.folder.name)
    assert result.returncode == 0, result.stderr
    assert "1.3.0" in result.stdout and "already" in result.stdout
    for command_line in (r"docker compose\b.*\bup\b.*--wait\b", r"docker compose\b.*\blogs\b"):
        assert re.search(command_line, result.stdout)
    assert (machine.files(), machine.stored(), machine.log("downloads"), machine.started()) == (*before, [], [])

    result = machine.install(*command, "--yes")

    assert result.returncode == 0, result.stderr
    assert machine.running() == dict.fromkeys(SERVICES, "1.2.0")
    assert machine.data() == ({"annotation 1.2.0", "api 1.2.0"}, {"1.2.0@example.com"})
    assert machine.files_except_backups() == files


def test_a_restore_without_any_working_database_changes_nothing(installed: Machine):
    installed.state["fails"] = "database 1.3.0"
    assert installed.install().returncode == 1
    [backup] = installed.backups()
    files, data = installed.files(), installed.data()
    installed.state["fails"] = "database"

    result = installed.install("--restore", backup.name, "--yes")

    assert result.returncode == 1
    assert result.stderr.strip()
    assert (installed.files(), installed.data()) == (files, data)
    assert "database" not in installed.running()
    assert not re.search(r"\b(is|are) running\b", result.stdout + result.stderr)


def test_keeps_every_backup(installed: Machine):
    """Also when the clock shows the same time for two of them."""
    installed.state["time"] = 1_800_000_000
    installed.write(EARLIER_BACKUP)

    first = _upgrade(installed)
    saved = installed.files()
    assert installed.install("--restore", first.name, "--yes").returncode == 0
    second = _upgrade(installed)

    assert installed.backups() == [first, second]
    after = installed.files()
    kept = {name: content for name, content in saved.items() if name.startswith("lang3s/backups/")}
    assert EARLIER_BACKUP.keys() <= kept.keys()
    assert kept.items() <= after.items()


@pytest.mark.parametrize("missing", ["backup", "dump", "content of the dump", "compose.yaml", "secrets", "final name"])
def test_refuses_an_incomplete_backup(installed: Machine, missing: str):
    backup = _upgrade(installed)
    if missing == "backup":
        shutil.rmtree(backup)
    elif missing == "final name":  # As after a power failure during the backup.
        backup = backup.rename(backup.with_name(f".{backup.name}.partial"))
    elif missing == "dump":
        _dump(backup).unlink()
    elif missing == "content of the dump":
        _dump(backup).write_bytes(b"")
    else:
        for path in list(backup.rglob(missing)):
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    installed.assert_refuses("--restore", backup.name, "--yes")


@pytest.mark.parametrize(
    "args",
    [
        ["--yes"],
        ["--yes", "--version", "1.3.0"],
        ["--restore"],
        ["--restore", ""],
        ["--restore", ".", "--yes"],
        ["--restore", "BACKUP", "--yes", "--version", "1.2.0"],
        ["--restore", "BACKUP", "--yes", "--domain", "lang3s.example.com"],
        ["--restore", "BACKUP"],  # There is no terminal for the question.
        ["other", "--restore", "BACKUP", "--yes"],
    ],
    ids=" ".join,
)
def test_refuses_wrong_options_for_restoring(installed: Machine, args: list[str]):
    backup = _upgrade(installed)
    installed.assert_refuses(*(backup.name if arg == "BACKUP" else arg for arg in args))


@pytest.mark.parametrize("typed", ["yes\n", "y\n", "\n", "\x03"], ids=["yes", "y", "only enter", "ctrl-c"])
def test_asks_before_it_replaces_newer_data(installed: Machine, typed: str):
    backup = _upgrade(installed)
    before = installed.files(), installed.stored()

    result, _ = _install_at_terminal(installed, "--restore", backup.name, typed=typed, hidden=False)

    if typed == "yes\n":
        assert result.returncode == 0, result.stderr
        assert installed.running() == dict.fromkeys(SERVICES, "1.2.0")
    else:
        assert (installed.files(), installed.stored()) == before


def test_restoring_a_backup_without_accounts_keeps_the_current_ones(installed: Machine):
    _remove_accounts(installed)
    backup = _upgrade(installed)

    result = installed.install("--restore", backup.name, "--yes")

    assert result.returncode == 0, result.stderr
    assert re.search(r"\b(accounts?|users?)\b", result.stdout + result.stderr, re.IGNORECASE)
    assert installed.running() == dict.fromkeys(SERVICES, "1.2.0")
    # The database had no rows yet at the time of the backup. The user is from 1.3.0.
    assert installed.data() == (set(), {"1.3.0@example.com"})


def test_a_restored_database_address_has_the_password_that_is_kept(installed: Machine):
    """Postgres keeps the password it was created with, so the one in the backup does not open it."""
    backup = _upgrade(installed)
    (installed.folder / "secrets" / "POSTGRES_PASSWORD").write_text("the-kept-password\n")
    (installed.folder / "secrets" / "DATABASE_URL").unlink()

    result = installed.install("--restore", backup.name, "--yes")

    assert result.returncode == 0, result.stderr
    assert installed.secret("POSTGRES_PASSWORD") == "the-kept-password\n"
    assert _database_password(installed.secret("DATABASE_URL")) == "the-kept-password"


def test_a_half_restored_backup_never_starts(installed: Machine):
    """Postgres has the data of the backup, but the accounts are still the current ones. Only a new restore helps."""
    files = installed.files()
    backup = _upgrade(installed)
    command = ["--restore", backup.name]
    installed.state["fails"] = "auth after Postgres"

    for _ in range(2):
        result = installed.install(*command, "--yes")

        assert result.returncode == 1
        assert "replace lang3s" in installed.log("events"), "it failed before it replaced the database"
        assert not WRITERS & installed.running().keys()
        assert not WRITERS & {event.split()[1] for event in installed.log("events") if event.startswith("start ")}
        command = _restore_command(result.stdout + result.stderr)
        assert any(backup.name in word for word in command)

    installed.state["fails"] = ""
    result = installed.install(*command, "--yes")

    assert result.returncode == 0, result.stderr
    assert installed.running() == dict.fromkeys(SERVICES, "1.2.0")
    assert installed.data() == ({"annotation 1.2.0", "api 1.2.0"}, {"1.2.0@example.com"})
    assert installed.files_except_backups() == files


BAD_ACCOUNTS = {"empty accounts": b"", "accounts in another format": b"This is not an SQLite database.\n" * 100}


@pytest.mark.parametrize("cause", ["pull 1.2.0", "corrupt dump", "pg_restore", "auth", *BAD_ACCOUNTS])
def test_a_failed_restore_keeps_the_current_version_and_data(installed: Machine, cause: str):
    backup = _upgrade(installed)
    if cause == "corrupt dump":
        content = _dump(backup).read_bytes()
        _dump(backup).write_bytes(content[: len(content) // 2])
    elif cause in BAD_ACCOUNTS:
        _file(backup, b"SQLite format 3\0").write_bytes(BAD_ACCOUNTS[cause])
    else:
        installed.state["fails"] = cause
    if cause == "pull 1.2.0":  # As after "docker image prune".
        images = installed.bin / "daemon" / "images.json"
        images.write_text(json.dumps([image for image in json.loads(images.read_text()) if ":1.2.0" not in image]))
    files = installed.files()
    rows, users = installed.data()

    result = installed.install("--restore", backup.name, "--yes")

    assert result.returncode == 1
    assert installed.files() == files
    events = installed.log("events")
    if cause == "pull 1.2.0":
        assert events == ["pull 1.2.0"]
    assert installed.running() == dict.fromkeys(SERVICES, "1.3.0")
    # The services of 1.3.0 may have written something while they stopped.
    assert installed.data() in (
        (rows, users),
        (rows | {"annotation 1.3.0", "api 1.3.0"}, users | {"1.3.0@example.com"}),
    )

    # What is left of the first attempt does not get in the way of the next one.
    if installed.state["fails"]:
        installed.state["fails"] = ""
        result = installed.install("--restore", backup.name, "--yes")
        assert result.returncode == 0, result.stderr
        assert installed.data() == (rows, users)
