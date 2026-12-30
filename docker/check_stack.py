#!/usr/bin/env python3
"""Check the built images, then start all of Lang3s with them twice. Needs only Python and Docker.

The first start is with a new database, the second with docker/check/old-database.sql, which has to be upgraded without
losing a row. The stack has its own project name, secrets and ports, and is removed afterwards, so it does not touch
another Lang3s on this machine. The models image and the annotation worker are not checked (see compose.ci.yaml).

With --upgrade, it checks docker/install.sh instead: it installs a version, upgrades it to the next one, and restores
the backup. Both versions use the same images, and the first one gets the older database, so that there is something to
upgrade. It does not check a change from the images of one release to those of another. The files of both versions come
from docker/release.py, with another project name and without the models, and a stand-in for curl "downloads" them.
"""

import argparse
import hashlib
import http.client
import json
import os
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import NoReturn
from urllib.parse import unquote, urlencode, urljoin

HERE = Path(__file__).resolve().parent
CI_COMPOSE_FILE = HERE / "compose.ci.yaml"
COMPOSE_FILES = [HERE / "compose.yaml", HERE / "compose.build.yaml", CI_COMPOSE_FILE]
OLD_DATABASE = HERE / "check" / "old-database.sql"

BACKEND = "lang3s-backend:local"
# Each image with its volume, which is a file system of its own.
IMAGES = {
    BACKEND: "/filestore",
    "lang3s-frontend:local": "/data",
    "lang3s-postgres:local": "/var/lib/postgresql/data",
}

# What Docker needs. Nothing else is passed on, because LANG3S_*, AGENT_* and COMPOSE_* would change the stack.
DOCKER_ENVIRONMENT = ("PATH", "HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK")

ADMIN_EMAIL = "admin@example.com"

COMMAND_TIMEOUT = 15 * 60  # Seconds. Only for a Docker that hangs: `up` has a shorter limit of its own.
REQUEST_TIMEOUT = 30

# Prints a line for each problem. By package name, because harmless packages also have files with "cuda" in their name.
FIND_CUDA = r"""
import importlib.metadata, re
import torch

names = {re.sub(r"[-_.]+", "-", d.metadata["Name"] or "").lower() for d in importlib.metadata.distributions()}
for name in sorted(names):
    if re.fullmatch(r"(nvidia|cuda|cupy|triton)(-.*)?|.*-(gpu|cuda\d*|cu\d+)(-.*)?", name):
        print("contains the CUDA package", name)
if torch.version.cuda is not None:
    print("contains a torch built for CUDA", torch.version.cuda)
"""

READ_REVISION = "SELECT version_num FROM public.alembic_version;"

# Copies every row to a schema that the migrations do not know. Leaves out what the extensions own, and partitions,
# whose rows are also in the parent table.
SAVE_ROWS = """
CREATE SCHEMA check_stack;
CREATE TABLE check_stack.old_rows (table_name text NOT NULL, content jsonb NOT NULL);
DO $$
DECLARE
    tbl text;
BEGIN
    FOR tbl IN
        SELECT relname FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p') AND NOT relispartition
            AND relname <> 'alembic_version'
            AND NOT EXISTS (
                SELECT FROM pg_depend
                WHERE classid = 'pg_class'::regclass AND objid = pg_class.oid AND deptype = 'e'
            )
    LOOP
        EXECUTE format('INSERT INTO check_stack.old_rows SELECT $1, to_jsonb(old_row) FROM public.%I AS old_row', tbl)
            USING tbl;
    END LOOP;
    IF NOT EXISTS (SELECT FROM check_stack.old_rows) THEN
        RAISE EXCEPTION 'the old database has no rows';
    END IF;
END $$;
"""

# Prints the tables in which an old row is missing or different. Columns that did not exist before are ignored.
FIND_LOST_ROWS = """
CREATE TEMPORARY TABLE lost (table_name text);
DO $$
DECLARE
    tbl text;
    old_content jsonb;
    new_columns text[];
BEGIN
    FOR tbl, old_content IN SELECT DISTINCT ON (table_name) table_name, content FROM check_stack.old_rows
    LOOP
        IF to_regclass(format('public.%I', tbl)) IS NULL THEN
            INSERT INTO lost VALUES (tbl);
            CONTINUE;
        END IF;
        new_columns := ARRAY(
            SELECT attname::text FROM pg_attribute
            WHERE attrelid = format('public.%I', tbl)::regclass AND attnum > 0 AND NOT attisdropped
                AND NOT old_content ? attname::text
        );
        EXECUTE format(
            'INSERT INTO lost SELECT $1 WHERE EXISTS ('
            'SELECT content FROM check_stack.old_rows WHERE table_name = $1 '
            'EXCEPT SELECT to_jsonb(new_row) - $2 FROM public.%I AS new_row)',
            tbl
        ) USING tbl, new_columns;
    END LOOP;
END $$;
SELECT table_name FROM lost ORDER BY table_name;
"""

# The versions of --upgrade.
OLD_VERSION, NEW_VERSION = "1.0.0", "1.1.0"

# Stands for curl. Copies the files of the releases, and leaves everything else to the real curl.
CURL = """#!/bin/sh
for argument; do
    [ "$previous" != --output ] || output=$argument
    previous=$argument
done
case $argument in
    https://github.com/*/releases/download/*) exec cp {releases}/"${{argument#*/releases/download/}}" "$output" ;;
esac
exec {curl} "$@"
"""

# Changes an old row, deletes another one and adds a new one.
CHANGE_ROWS = """
UPDATE documents SET title = 'Changed after the upgrade' WHERE id = 'old-1';
DELETE FROM documents WHERE id = 'old-2';
INSERT INTO documents (id, title) VALUES ('new-1', 'Added after the upgrade');
"""
READ_DOCUMENTS = "SELECT id || '=' || md5(title) FROM documents ORDER BY id;"
DELETE_USERS = """
const db = new (require("better-sqlite3"))(process.env.AUTH_DATABASE_URL);
db.pragma("foreign_keys = ON");
db.exec("DELETE FROM user");
"""


class CheckError(Exception):
    """A check failed. The message says which one."""


class Output:
    """Prints, with every known secret replaced by ***."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def hide(self, *values: str) -> None:
        self._secrets |= {value for value in values if value}

    def print(self, text: str) -> None:
        # The longest first, because one secret can contain another.
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, "***")
        print(text, flush=True)


class Docker:
    """Runs programs in `folder`, with an environment that has nothing of the developer's Lang3s settings."""

    def __init__(self, folder: Path, settings: dict[str, str]) -> None:
        self._folder = folder
        inherited = {k: v for k, v in os.environ.items() if k in DOCKER_ENVIRONMENT or k.startswith("DOCKER_")}
        self._environment = inherited | settings

    def run(self, *args: str, stdin: str = "") -> str:
        return self.run_program("docker", *args, stdin=stdin)

    def run_program(self, *command: str, stdin: str = "", path: Path | None = None) -> str:
        """Returns the standard output. Fails with everything the command printed.

        Programs are searched in `path` first.
        """
        name = " ".join(command[:2])
        environment = self._environment | ({"PATH": f"{path}:{self._environment['PATH']}"} if path else {})
        try:
            process = subprocess.Popen(
                command,
                # Compose also reads a .env file in the current folder.
                cwd=self._folder,
                env=environment,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
                # So that a signal reaches everything that the program started.
                start_new_session=True,
            )
        except OSError as error:
            raise CheckError(f"cannot run {command[0]}: {error}") from None
        with process:
            try:
                out, err = process.communicate(stdin, timeout=COMMAND_TIMEOUT)
            except BaseException as error:
                # Also when this script is interrupted. It gets time to finish what it is doing.
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                if isinstance(error, subprocess.TimeoutExpired):
                    raise CheckError(f"{name} did not end within {COMMAND_TIMEOUT} seconds") from None
                raise
        if process.returncode != 0:
            raise CheckError(f"exit code {process.returncode}\n{err}{out}".rstrip())
        return out


# --- Images -----------------------------------------------------------------------------------------------------------


def image_problems(docker: Docker) -> list[str]:
    problems: list[str] = []

    def run(image: str, program: str, *args: str, user: str | None = None) -> list[str]:
        options = ["--rm", "--network", "none", "--entrypoint", program, *(["--user", user] if user else [])]
        try:
            return docker.run("run", *options, image, *args).splitlines()
        except CheckError as error:
            problems.append(f"{image}: cannot check it with {program}: {error}")
            return []

    for image, volume in IMAGES.items():
        if run(image, "id", "-u") == ["0"]:
            problems.append(f"{image}: runs as root")
        # As root, to see every folder. -xdev leaves out /proc and /sys.
        names = ["(", "-name", ".env", "-o", "-name", ".env.*", ")"]
        files = run(image, "find", "/", volume, "-xdev", *names, "!", "-type", "d", user="0")
        problems += [f"{image}: contains {file}" for file in files]
    problems += [f"{BACKEND}: {problem}" for problem in run(BACKEND, "python", "-c", FIND_CUDA)]
    return problems


# --- The stack --------------------------------------------------------------------------------------------------------


def create_secrets(folder: Path, output: Output) -> str:
    """Writes the secret files that compose.yaml needs, and returns the passphrase for the install page."""
    password, passphrase = secrets.token_hex(32), secrets.token_hex(32)
    values = {
        "POSTGRES_PASSWORD": password,
        "DATABASE_URL": f"postgresql://postgres:{password}@database:5432/lang3s",
        "BETTER_AUTH_SECRET": secrets.token_hex(32),
        "ADMIN_PASSPHRASE": passphrase,
        "SYSTEM_KEY": secrets.token_hex(32),
        "AGENT_API_KEY": "",
    }
    output.hide(*values.values())
    folder.mkdir()
    for name, value in values.items():
        file = folder / name
        file.write_text(value)
        # The containers read it as users that do not exist here. The folder around it is private.
        file.chmod(0o644)
    return passphrase


class Stack:
    """The Compose project of one run of this script."""

    def __init__(self, docker: Docker, folder: Path, name: str, files: list[Path]) -> None:
        self._docker = docker
        self._options = ["--project-name", name, "--project-directory", str(folder)]
        for file in files:
            self._options += ["--file", str(file)]

    def compose(self, *args: str, stdin: str = "") -> str:
        try:
            return self._docker.run("compose", *self._options, *args, stdin=stdin)
        except CheckError as error:
            raise CheckError(f"docker compose {args[0]} failed: {error}") from None

    def up(self, *services: str) -> None:
        self.compose("up", "--no-build", "--quiet-pull", "--wait", "--wait-timeout", "300", *services)

    def down(self) -> None:
        self.compose("down", "--volumes", "--remove-orphans")

    def sql(self, sql: str, database: str = "lang3s") -> list[str]:
        psql = ["psql", "--username=postgres", f"--dbname={database}", "--no-psqlrc", "--quiet", "--tuples-only"]
        psql += ["--no-align", "--set=ON_ERROR_STOP=1"]
        return self.compose("exec", "-T", "database", *psql, stdin=sql).split()

    def revision(self) -> str:
        return " ".join(self.sql(READ_REVISION))


# --- The app ----------------------------------------------------------------------------------------------------------


class RemoteForm(HTMLParser):
    """The form of a page as a browser without JavaScript sees it: where it is sent, and its fields."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.action: str | None = None
        self.fields: dict[str, str] = {}
        self._inside = False
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "form" and self.action is None and values.get("action", "").startswith("?/remote="):
            self.action = values["action"]
            self._inside = True
        elif tag == "input" and self._inside and values.get("name"):
            self.fields[values["name"]] = values.get("value", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False


class App:
    """Sends requests to the published port, as a browser does."""

    def __init__(self, port: int, output: Output) -> None:
        self._port = port
        self._output = output
        # Browsers leave out the default port.
        self.origin = "http://localhost" if port == 80 else f"http://localhost:{port}"

    def request(
        self, method: str, path: str, expected: int | None, body: str | None = None, **headers: str
    ) -> tuple[http.client.HTTPMessage, str]:
        """Returns the headers and the body of the answer. Redirects are not followed."""
        sent = {name.replace("_", "-"): value for name, value in headers.items()}
        if method == "POST":
            sent["Origin"] = self.origin
        connection = http.client.HTTPConnection("localhost", self._port, timeout=REQUEST_TIMEOUT)
        try:
            connection.request(method, path, body, sent)
            response = connection.getresponse()
            text = response.read().decode(errors="replace")
        except http.client.HTTPException as error:
            raise CheckError(f"{method} {path}: {type(error).__name__}") from None
        finally:
            connection.close()
        for cookie in response.headers.get_all("Set-Cookie", []):
            name, _, value = cookie.partition(";")[0].partition("=")
            if "session" in name.lower():
                # The value is the token with a signature, URL-encoded.
                for form in (value, unquote(value)):
                    self._output.hide(form, form.partition(".")[0])
        if expected is not None and response.status != expected:
            raise CheckError(f"{method} {path}: status {response.status} instead of {expected}\n{text}")
        return response.headers, text

    def wait_until_reachable(self) -> None:
        """The containers are healthy, but Docker on macOS opens the port a little later."""
        deadline = time.monotonic() + 30
        while True:
            try:
                self.request("GET", "/api/py/health", None)
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)

    def install(self, admin: dict[str, str]) -> None:
        _, page = self.request("GET", "/install", 200)
        form = RemoteForm(page)
        if form.action is None:
            raise CheckError("GET /install: the page has no form")
        # The name of a field ends with "/" and the id of the form.
        names = {name.partition("/")[0]: name for name in form.fields}
        if missing := admin.keys() - names.keys():
            raise CheckError(f"GET /install: the form has no field for {', '.join(sorted(missing))}")
        fields = form.fields | {names[name]: value for name, value in admin.items()}
        self.request(
            "POST",
            urljoin("/install", form.action),
            303,
            urlencode(fields),
            Content_Type="application/x-www-form-urlencoded",
            Accept="text/html",
        )

    def sign_in(self, email: str, password: str) -> str:
        """Returns a token for the API."""
        credentials = json.dumps({"email": email, "password": password})
        headers, _ = self.request("POST", "/api/auth/sign-in/email", 200, credentials, Content_Type="application/json")
        cookie = "; ".join(value.partition(";")[0] for value in headers.get_all("Set-Cookie", []))
        _, body = self.request("GET", "/api/auth/token", 200, Cookie=cookie)
        try:
            token = json.loads(body)["token"]
        except (ValueError, KeyError, TypeError):
            token = None
        # The body is not shown, because it may have the token in another form.
        if not isinstance(token, str) or not token:
            raise CheckError("GET /api/auth/token: the answer has no token")
        self._output.hide(token)
        return token


def check_app(app: App, passphrase: str, output: Output) -> str:
    """Checks a stack that has no users yet. Returns the password of the admin."""
    email, password = ADMIN_EMAIL, secrets.token_hex(16)
    output.hide(password)
    try:
        app.wait_until_reachable()
        app.request("GET", "/api/py/health", 200)
        headers, _ = app.request("GET", "/", None)
        if (location := headers.get("Location")) != "/install":
            raise CheckError(f"GET /: redirects to {location} instead of /install")
        app.install({"name": "Admin", "email": email, "password": password, "passphrase": passphrase})
        output.print("  The admin is created")
        check_sign_in(app, password, output)
    except OSError as error:
        raise CheckError(f"no answer at {app.origin}: {error}") from None
    return password


def check_sign_in(app: App, password: str, output: Output) -> None:
    token = app.sign_in(ADMIN_EMAIL, password)
    app.request("GET", "/api/py/doc", 401)
    app.request("GET", "/api/py/doc", 200, Authorization=f"Bearer {token}")
    output.print("  The API answers after sign-in")


def check_stack(stack: Stack, app: App, passphrase: str, output: Output) -> None:
    output.print("Starting the stack with a new database")
    stack.up()
    check_app(app, passphrase, output)
    newest = stack.revision()
    output.print(f"  The database is at revision {newest}")
    stack.down()

    output.print("Starting the stack with an older database")
    stack.up("database")
    stack.sql(OLD_DATABASE.read_text(encoding="utf-8"))
    old = stack.revision()
    if old == newest:
        raise CheckError(f"{OLD_DATABASE.name} is not older: both databases are at revision {old}")
    output.print(f"  The database is at revision {old}")
    stack.sql(SAVE_ROWS)
    stack.up()
    check_app(app, passphrase, output)
    upgraded = stack.revision()
    if upgraded != newest:
        raise CheckError(f"the older database is at revision {upgraded} after the upgrade instead of {newest}")
    check_old_rows(stack)
    output.print(f"  The database is at revision {upgraded}, with all its rows")


def check_old_rows(stack: Stack) -> None:
    if lost := stack.sql(FIND_LOST_ROWS):
        raise CheckError(f"rows were lost or changed in: {', '.join(lost)}")


def show_logs(stack: Stack, output: Output) -> None:
    for args in (["ps", "-a"], ["logs", "--no-color"]):
        output.print(f"\n--- docker compose {' '.join(args)}")
        try:
            output.print(stack.compose(*args))
        except CheckError as error:
            output.print(str(error))


# --- Upgrade and restore ----------------------------------------------------------------------------------------------


class Installer:
    """The install.sh of two releases that exist only in `folder`, for a Compose project of this run."""

    def __init__(self, docker: Docker, folder: Path, output: Output) -> None:
        self._docker = docker
        self._output = output
        self._releases = folder / "releases"
        self._bin = folder / "bin"
        self.name = f"lang3s-check-{secrets.token_hex(4)}"
        self.folder = folder / "installed"
        # Images of an owner that does not exist, so nothing can be downloaded or mixed up with a real release.
        self._tags = {
            f"ghcr.io/{self.name}/{image.partition(':')[0]}:{version}": image
            for image in IMAGES
            for version in (OLD_VERSION, NEW_VERSION)
        }

    def compose_file(self, version: str) -> Path:
        return self._releases / f"v{version}" / "compose.yaml"

    def prepare(self) -> None:
        for version in (OLD_VERSION, NEW_VERSION):
            self._make_release(version)
        self._bin.mkdir()
        curl = shutil.which("curl")
        if not curl:
            raise CheckError("curl is not installed")
        (self._bin / "curl").write_text(CURL.format(releases=shlex.quote(str(self._releases)), curl=shlex.quote(curl)))
        (self._bin / "curl").chmod(0o755)
        for tag, image in self._tags.items():
            self._docker.run("tag", image, tag)

    def _make_release(self, version: str) -> None:
        source = self._releases / f"source-{version}"
        (source / "docker").mkdir(parents=True)
        (source / "package.json").write_text(json.dumps({"version": version}))
        for name in ("release.py", "install.sh", "compose.yaml"):
            text = (HERE / name).read_text(encoding="utf-8")
            # The project name is also in install.sh, in the name of a volume.
            (source / "docker" / name).write_text(text.replace("lang3s-app", self.name), encoding="utf-8")
        compose_file = self.compose_file(version)
        out = compose_file.parent
        script = str(source / "docker" / "release.py")
        self._docker.run_program(
            sys.executable, script, "files", "--repository", f"{self.name}/lang3s", "--out", str(out)
        )

        files = ["--file", str(compose_file), "--file", str(CI_COMPOSE_FILE)]
        merged = self._docker.run("compose", *files, "config", "--no-interpolate", "--no-path-resolution")
        old_sum = hashlib.sha256(compose_file.read_bytes()).hexdigest()
        compose_file.write_text(merged, encoding="utf-8")
        sums = (out / "SHA256SUMS").read_text()
        (out / "SHA256SUMS").write_text(sums.replace(old_sum, hashlib.sha256(compose_file.read_bytes()).hexdigest()))

    def run(self, version: str, *options: str) -> None:
        """Runs the install.sh of a version. Fails if that does."""
        script = str(self._releases / f"v{version}" / "install.sh")
        try:
            self._docker.run_program("sh", script, str(self.folder), *options, path=self._bin)
        finally:
            for file in self.folder.glob("secrets/*"):
                self._output.hide(file.read_text().strip())

    def backup(self) -> Path:
        backups = list((self.folder / "backups").iterdir())
        if len(backups) != 1:
            raise CheckError(f"there are {len(backups)} backups instead of one")
        return backups[0]

    def stack(self) -> Stack:
        return Stack(self._docker, self.folder, self.name, [self.compose_file(OLD_VERSION)])

    def remove(self) -> None:
        """Removes the containers and volumes, then the names that `prepare` gave the images."""
        try:
            if self.compose_file(OLD_VERSION).exists():
                self.stack().down()
        finally:
            self._remove_tags()

    def _remove_tags(self) -> None:
        if tags := self._docker.run("image", "ls", "--format", "{{.Repository}}:{{.Tag}}", f"ghcr.io/{self.name}/*"):
            self._docker.run("image", "rm", *tags.split())


def check_upgrade(installer: Installer, stack: Stack, app: App, ports: list[str], output: Output) -> None:
    output.print(f"Installing version {OLD_VERSION}")
    installer.run(OLD_VERSION, *ports)
    password = check_app(app, (installer.folder / "secrets" / "ADMIN_PASSPHRASE").read_text().strip(), output)
    newest = stack.revision()
    stack.compose("stop", "api")
    stack.sql("DROP DATABASE lang3s WITH (FORCE);\nCREATE DATABASE lang3s;", database="postgres")
    stack.sql(OLD_DATABASE.read_text(encoding="utf-8"))
    old = stack.revision()
    if old == newest:
        raise CheckError(f"{OLD_DATABASE.name} is not older: both databases are at revision {old}")
    stack.sql(SAVE_ROWS)
    documents = stack.sql(READ_DOCUMENTS)
    output.print(f"  It has an older database, at revision {old}")

    output.print(f"Upgrading to version {NEW_VERSION}")
    installer.run(NEW_VERSION)
    app.wait_until_reachable()
    if (upgraded := stack.revision()) != newest:
        raise CheckError(f"the database is at revision {upgraded} after the upgrade instead of {newest}")
    check_old_rows(stack)
    output.print(f"  The database is at revision {upgraded}, with all its rows")
    check_sign_in(app, password, output)

    stack.sql(CHANGE_ROWS)
    stack.compose("exec", "-T", "frontend", "node", "-e", DELETE_USERS)
    changed = stack.sql(READ_DOCUMENTS)
    output.print("  Rows are changed, deleted and added, and the admin is deleted")

    output.print("Restoring a damaged backup")
    backup = installer.backup()
    damaged = installer.folder / "damaged"
    shutil.copytree(backup, damaged)
    os.truncate(damaged / "database.dump", (damaged / "database.dump").stat().st_size // 2)
    try:
        installer.run(NEW_VERSION, "--restore", str(damaged), "--yes")
    except CheckError as error:
        # Only this failure is the right one.
        if "the database in the backup cannot be restored" not in str(error):
            raise
    else:
        raise CheckError("restoring a damaged backup did not fail")
    app.wait_until_reachable()
    app.request("GET", "/api/py/health", 200)
    if stack.sql(READ_DOCUMENTS) != changed:
        raise CheckError("restoring a damaged backup changed the data")
    credentials = json.dumps({"email": ADMIN_EMAIL, "password": password})
    app.request("POST", "/api/auth/sign-in/email", 401, credentials, Content_Type="application/json")
    output.print("  It fails, and the current version runs with its data")

    output.print("Restoring the backup")
    installer.run(NEW_VERSION, "--restore", backup.name, "--yes")
    app.wait_until_reachable()
    if f"lang3s-backend:{OLD_VERSION}" not in (installer.folder / "compose.yaml").read_text():
        raise CheckError(f"version {OLD_VERSION} is not back")
    check_old_rows(stack)
    if stack.sql(READ_DOCUMENTS) != documents:
        raise CheckError("the documents are not those from before the upgrade")
    output.print(f"  Version {OLD_VERSION} is back, with exactly its documents")
    check_sign_in(app, password, output)


# --- Running ----------------------------------------------------------------------------------------------------------


def interrupt(signum: int, _: object) -> NoReturn:
    ignore_signals()
    raise SystemExit(f"Interrupted by {signal.Signals(signum).name}")


def ignore_signals() -> None:
    """From here on, only cleaning up is left, and it has to finish."""
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, signal.SIG_IGN)


def free_ports() -> list[int]:
    with socket.socket() as first, socket.socket() as second:
        first.bind(("", 0))
        second.bind(("", 0))
        return [first.getsockname()[1], second.getsockname()[1]]


def run(folder: Path, port: int | None, upgrade: bool, output: Output) -> bool:
    ports = free_ports()
    http_port = port or ports[0]
    https_port = next(other for other in reversed(ports) if other != http_port)
    app = App(http_port, output)
    if upgrade:
        return run_upgrade(folder, app, ["--http-port", str(http_port), "--https-port", str(https_port)], output)
    docker = Docker(folder, {"LANG3S_HTTP_PORT": str(http_port), "LANG3S_HTTPS_PORT": str(https_port)})

    output.print("Checking the images")
    if problems := image_problems(docker):
        output.print("\n".join(["FAILED: the images have problems", *problems]))
        return False

    passphrase = create_secrets(folder / "secrets", output)
    stack = Stack(docker, folder, f"lang3s-check-{secrets.token_hex(4)}", COMPOSE_FILES)
    return run_check(lambda: check_stack(stack, app, passphrase, output), stack, stack.down, output)


def run_upgrade(folder: Path, app: App, ports: list[str], output: Output) -> bool:
    installer = Installer(Docker(folder, {}), folder, output)
    stack = installer.stack()

    def check() -> None:
        installer.prepare()
        check_upgrade(installer, stack, app, ports, output)

    return run_check(check, stack, installer.remove, output)


def run_check(check: Callable[[], None], stack: Stack, remove: Callable[[], None], output: Output) -> bool:
    """Runs a check, and removes everything afterwards. Prints why it failed, with the logs of the stack."""
    passed = False
    try:
        check()
        passed = True
    except (CheckError, OSError) as error:
        output.print(f"FAILED: {error}")
        show_logs(stack, output)
        output.print(f"\nFAILED (details are above the logs): {str(error).splitlines()[0]}")
    finally:
        ignore_signals()
        output.print("Removing the stack")
        try:
            remove()
        except CheckError as error:
            output.print(f"FAILED to remove the stack: {error}")
            passed = False
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the built images, then start Lang3s with them twice.")
    parser.add_argument("--port", type=int, help="port for HTTP on this machine (default: a free one)")
    parser.add_argument("--upgrade", action="store_true", help="check install.sh instead: install, upgrade and restore")
    args = parser.parse_args()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, interrupt)
    output = Output()
    # Only this user can open the folder.
    with tempfile.TemporaryDirectory(prefix="lang3s-check-") as folder:
        passed = run(Path(folder).resolve(), args.port, args.upgrade, output)
    if passed:
        output.print("All checks passed. The models image and the annotation worker were not checked.")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
