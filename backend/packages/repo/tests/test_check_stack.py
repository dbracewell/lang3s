"""Story 188-image-ci: `docker/check_stack.py`, which checks the built images and starts the stack twice.

The script runs with a stand-in `docker`, the only program on its PATH. The stand-in passes every call to this process,
where `Docker` keeps the state of the stack and, while it is up, plays the app at the published port. A call that no
real stack would accept, or that breaks the isolation from the developer's own stack, is recorded in `Docker.problems`.

What needs real containers (the images themselves, the SQL, the real sign-in) is checked by the `images` job.
"""

import json
import re
import secrets
import shlex
import shutil
import signal
import socketserver
import stat
import subprocess
import sys
import threading
import traceback
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import pytest

DOCKER_DIR = Path(__file__).resolve().parents[4] / "docker"

BACKEND, FRONTEND, POSTGRES = IMAGES = ("lang3s-backend:local", "lang3s-frontend:local", "lang3s-postgres:local")
SERVICES = {"proxy", "frontend", "api", "annotation", "migrate", "models", "database", "redis"}
SECRETS = ("POSTGRES_PASSWORD", "DATABASE_URL", "BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY", "AGENT_API_KEY")
OLD_REVISION = "0009_add_kb_tables"  # Of docker/check/old-database.sql.
NEW_REVISION = "0099_newest"

# In the shell and the secrets folder of the developer who runs the script.
DEVELOPER = {
    "LANG3S_DOMAIN": "developer.example.com",
    "LANG3S_LAN_ADDRESS": "192.168.1.20",
    "LANG3S_HTTP_PORT": "8123",
    "LANG3S_VERSION": "9.9.9",
    "COMPOSE_PROFILES": "*",
    "AGENT_BASE_URL": "http://developer.example.com/v1",
}

LOG_LINE = "api-1  | KeyError: 'boom'"
PS_LINE = "lang3s-check-migrate-1  Exited (1)"
HTTP_CHECKS = {"health", "first page", "install", "sign-in", "API without a token", "API"}

CLIENT = """
import json, os, socket, sys

request = {"argv": sys.argv[2:], "env": dict(os.environ), "stdin": sys.stdin.buffer.read().decode()}
with socket.create_connection(("127.0.0.1", int(sys.argv[1]))) as connection:
    connection.sendall(json.dumps(request).encode() + b"\\n")
    code, out, err = json.loads(connection.makefile("rb").read())
sys.stdout.write(out)
sys.stderr.write(err)
sys.exit(code)
"""

type Result = tuple[int, str, str]  # Exit code, stdout, stderr.


def _values(args: list[str], *names: str) -> list[str]:
    """The values given to an option, written as `--name value` or `--name=value`."""
    spaced = [value for name, value in zip(args, args[1:], strict=False) if name in names]
    return spaced + [arg.partition("=")[2] for arg in args if arg.partition("=")[0] in names and "=" in arg]


@dataclass
class Stack:
    """A Compose project that has containers or volumes."""

    secrets: dict[str, str] = field(default_factory=dict)
    revision: str | None = None
    has_old_rows: bool = False
    upgraded: bool = False
    app: ThreadingHTTPServer | None = None
    admin: dict[str, str] | None = None
    token: str = field(default_factory=lambda: secrets.token_hex(16))
    jwt: str = field(default_factory=lambda: f"eyJhbGciOiJFZERTQSJ9.{secrets.token_hex(16)}.{secrets.token_hex(16)}")
    passed: set[str] = field(default_factory=set)


@dataclass
class Docker:
    """The stand-in's behavior. The fields up to `problems` are what a test breaks."""

    checkout: Path
    tmp: Path
    uids: dict[str, str] = field(default_factory=dict)
    env_files: dict[str, str] = field(default_factory=dict)
    cuda_package: str | None = None
    torch_cuda: str | None = None
    crash: str | None = None  # The check of the backend image, "load" or "compare".
    up_fails: str | None = None  # On a "new" or an "old" database.
    up_hangs: bool = False
    down_fails: bool = False
    health: int = 200
    first_page: str = "/install"
    install: int = 303
    session_cookie: str = "better-auth.session_token"
    token_end: str = ""
    api: int = 200
    api_without_token: int = 401
    head: str = NEW_REVISION
    upgraded_revision: str | None = None
    lost: str = ""

    problems: list[str] = field(default_factory=list)
    calls: list[list[str]] = field(default_factory=list)
    image_checks: set[tuple[str, str]] = field(default_factory=set)
    stacks: dict[str, Stack] = field(default_factory=dict)
    runs: list[Stack] = field(default_factory=list)
    ports: set[int] = field(default_factory=set)
    generated: set[str] = field(default_factory=set)
    hanging: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)

    def leak(self) -> str:
        """Every secret there is so far, as an error message or a log could contain them."""
        return " ".join(sorted(self.generated))

    def call(self, argv: list[str], env: dict[str, str], stdin: str) -> Result:
        self.calls.append(argv)
        if argv[:1] == ["run"]:
            return self._run_image(argv[1:], stdin)
        if argv[:1] == ["compose"]:
            return self._compose(argv[1:], env, stdin)
        return self._problem(f"unexpected call: {argv}")

    def _problem(self, message: str) -> Result:
        self.problems.append(message)
        return 1, "", message

    # --- docker run ---

    def _run_image(self, args: list[str], stdin: str) -> Result:
        image = next((arg for arg in args if arg in IMAGES), None)
        if image is None or "--rm" not in args:
            return self._problem(f"unexpected docker run: {args}")
        options, words = args[: args.index(image)], args[args.index(image) + 1 :]
        words = _values(options, "--entrypoint") + words
        if Path(words[0]).name in ("sh", "bash"):
            words = shlex.split(words[-1])
        user = (_values(options, "--user", "-u") or [self.uids.get(image, "10001")])[0]
        tools = [re.sub(r"[\d.]+$", "", Path(word).name) for word in words]
        tool = next((tool for tool in tools if tool in ("id", "find", "python")), "")
        self.image_checks.add((image, tool))
        if tool and self.crash == tool and image == BACKEND:
            return 126, "", "exec format error"
        if tool == "id":
            return 0, f"{user}\n", ""
        if tool == "find":
            if user.partition(":")[0] not in ("0", "root"):
                return 1, "", "find: '/root': Permission denied\n"
            file = self.env_files.get(image, "")
            found = any(Path(file).match(pattern) for pattern in _values(words, "-name")) if file else False
            return 0, f"{file}\n" if found else "", ""
        if tool == "python" and image == BACKEND:
            return self._python(words[tools.index("python") + 1 :], stdin)
        return self._problem(f"unexpected command in {image}: {words}")

    def _python(self, args: list[str], stdin: str) -> Result:
        """Runs the call for real, in an environment with only these packages."""
        site = self.tmp.parent / "site-packages"
        for name in filter(None, ("torch", "numpy", self.cuda_package)):
            info = site / f"{name.replace('-', '_')}-1.0.dist-info"
            info.mkdir(parents=True, exist_ok=True)
            (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
        (site / "torch").mkdir(exist_ok=True)
        (site / "torch" / "version.py").write_text(f"cuda = {self.torch_cuda!r}\n")
        (site / "torch" / "__init__.py").write_text("from . import version\n__version__ = '1.0'\n")
        result = subprocess.run(
            [sys.executable, "-S", *(arg for arg in args if arg not in ("-I", "-E"))],
            env={"PYTHONPATH": str(site)},
            input=stdin,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        return result.returncode, result.stdout, result.stderr

    # --- docker compose ---

    def _compose(self, args: list[str], env: dict[str, str], stdin: str) -> Result:
        start = 0
        while args[start].startswith("-"):
            start += 1 if "=" in args[start] else 2  # Every global option used here takes a value.
        options, command, args = args[:start], args[start], args[start + 1 :]
        names, folders = _values(options, "--project-name", "-p"), _values(options, "--project-directory")
        files = [(self.checkout / file).resolve() for file in _values(options, "--file", "-f")]
        if len(names) != 1 or not names[0].startswith("lang3s-check") or len(folders) != 1:
            return self._problem(f"not a project of its own: {options}")
        if files != [self.checkout / "docker" / f"compose{kind}.yaml" for kind in ("", ".build", ".ci")]:
            return self._problem(f"wrong Compose files: {files}")
        folder = Path(folders[0]).resolve()
        if not folder.is_relative_to(self.tmp) or stat.S_IMODE(folder.stat().st_mode) & 0o077:
            return self._problem(f"not a private temporary folder: {folder}")
        settings = self._settings(folder, options) | env
        if inherited := [name for name, value in DEVELOPER.items() if settings.get(name) == value]:
            return self._problem(f"the developer's settings reach Compose: {inherited}")

        stack = self.stacks.get(names[0])
        match command:
            case "up":
                return self._up(self.stacks.setdefault(names[0], Stack()), args, folder, settings)
            case "exec":
                return self._exec(stack, args, stdin)
            case "ps":
                # Without --all, containers that have exited are missing.
                return 0, f"{PS_LINE}\n" if stack and {"-a", "--all"} & set(args) else "", ""
            case "logs":
                return 0, f"{LOG_LINE}\napi-1  | {self.leak()}\n" if stack else "", ""
            case "down":
                return self._down(names[0], args)
        return self._problem(f"unexpected docker compose {command}")

    def _settings(self, folder: Path, options: list[str]) -> dict[str, str]:
        files = [Path(file) for file in _values(options, "--env-file")] or [folder / ".env"]
        lines = [line for file in files if file.is_file() for line in file.read_text().splitlines()]
        return {name: value for name, _, value in (line.partition("=") for line in lines)}

    def _up(self, stack: Stack, args: list[str], folder: Path, settings: dict[str, str]) -> Result:
        services = [arg for arg in args if arg in SERVICES]
        if "--wait" not in args or services not in ([], ["database"]):
            return self._problem(f"unexpected docker compose up {args}")
        for name in SECRETS:
            file = folder / "secrets" / name
            # The containers read the files as users of their own.
            if not file.is_file() or not file.stat().st_mode & stat.S_IROTH:
                return self._problem(f"the containers cannot read the secret {name}")
            stack.secrets[name] = file.read_text().strip()
        self.generated |= {value for value in stack.secrets.values() if value}
        if services:
            return 0, "", ""

        if self.up_hangs:
            self.hanging.set()
            self.release.wait(30)
        if f":{stack.secrets['POSTGRES_PASSWORD']}@database" not in stack.secrets["DATABASE_URL"]:
            return self._problem("DATABASE_URL does not have the password of the database")
        if self.up_fails == ("old" if stack.has_old_rows else "new"):
            return 1, "", f"service migrate didn't complete successfully: exit 1: {self.leak()}\n"
        stack.revision = self.upgraded_revision if stack.has_old_rows and self.upgraded_revision else self.head
        stack.upgraded = True
        self.runs.append(stack)
        port = int(settings.get("LANG3S_HTTP_PORT") or 80)
        self.ports.add(port)
        stack.app = _app(self, stack, port)
        return 0, "", ""

    def _exec(self, stack: Stack | None, args: list[str], stdin: str) -> Result:
        if stack is None:
            return 1, "", 'service "database" is not running\n'
        words = [arg for arg in args if not arg.startswith("-")]
        if words[:2] != ["database", "psql"]:
            return self._problem(f"unexpected docker compose exec {args}")
        failed = (3, "", f"psql: error: {self.leak()}\n")
        if (self.checkout / "docker" / "check" / "old-database.sql").read_text() in stdin:
            if self.crash == "load" or stack.revision:
                return failed
            stack.revision, stack.has_old_rows = OLD_REVISION, True
            return 0, "SET\nCOPY 1\n", ""
        if "version_num" in stdin + " ".join(args):
            return 0, f"{stack.revision}\n", ""
        if stack.has_old_rows and stack.upgraded:
            return failed if self.crash == "compare" else (0, self.lost, "")
        return 0, "", ""

    def _down(self, name: str, args: list[str]) -> Result:
        if self.down_fails:
            return 1, "", "volume is in use\n"
        if stack := self.stacks.get(name):
            if stack.app:
                stack.app.shutdown()
                stack.app.server_close()
                stack.app = None
            if {"--volumes", "-v"} & set(args):
                del self.stacks[name]
        return 0, "", ""


# --- The app ----------------------------------------------------------------------------------------------------------

FORM = "1a2b3c/install"  # SvelteKit's id of the form.
ADMIN_FIELDS = ("name", "email", "password", "passphrase")
HIDDEN = ("i:step", 'a&b "1"')


def _app(docker: Docker, stack: Stack, port: int) -> ThreadingHTTPServer:
    """Serves what the proxy, the frontend and the API answer in a stack that is up."""
    origin = f"http://localhost:{port}"
    # As better-auth does: the cookie is the token with a signature, URL-encoded.
    token = stack.token + docker.token_end
    cookie = f"{docker.session_cookie}={quote(f'{token}.c2ln=', safe='')}"

    class App(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def reply(self, status: int, body: str = "", **headers: str) -> None:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body.encode())

        def expect(self, check: str, status: int, expected: int, body: str) -> None:
            """Answers a request that the script checks, with every secret in the body if the answer is wrong."""
            if status == expected:
                stack.passed.add(check)
            self.reply(status, body if status == expected else f"{body} {docker.leak()}")

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if self.headers["Host"] != f"localhost:{port}":
                self.reply(400, "wrong host")
            elif path == "/":
                stack.passed.add("first page")
                self.reply(302, Location="/auth" if stack.admin else docker.first_page)
            elif path == "/install" and not stack.admin:
                hidden = 'name="i:step" type="hidden" value="a&amp;b &quot;1&quot;"'
                inputs = "".join(f'<input id="{name}" name="{name}/{FORM}">' for name in ADMIN_FIELDS)
                form = f'<form class="space-y-5" method="POST" action="?/remote={FORM}"><input {hidden}>{inputs}</form>'
                self.reply(200, f"<!doctype html><title>Install</title>{form}", Content_Type="text/html")
            elif path == "/api/py/health":
                self.expect("health", docker.health, 200, '{"status":"ok"}')
            elif path == "/api/auth/token" and cookie in self.headers.get("Cookie", ""):
                docker.generated.add(stack.jwt)
                self.reply(200, json.dumps({"token": stack.jwt}), Content_Type="application/json")
            elif path == "/api/py/doc" and self.headers.get("Authorization") == f"Bearer {stack.jwt}":
                self.expect("API", docker.api, 200, "[]")
            elif path == "/api/py/doc":
                self.expect("API without a token", docker.api_without_token, 401, "[]")
            else:
                self.reply(401 if path.startswith("/api/") else 404)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.path == f"/install?/remote={FORM}":
                self.install({name: value for name, [value] in parse_qs(body).items()})
            elif self.path == "/api/auth/sign-in/email" and stack.admin:
                given = json.loads(body)
                if any(given.get(name) != stack.admin[name] for name in ("email", "password")):
                    return self.reply(401, "wrong password")
                stack.passed.add("sign-in")
                docker.generated.add(token)
                answer = json.dumps({"redirect": False, "token": token})
                self.reply(200, answer, Set_Cookie=f"{cookie}; Max-Age=604800; Path=/; HttpOnly")
            else:
                self.reply(404)

        def install(self, fields: dict[str, str]) -> None:
            # SvelteKit refuses forms of other sites.
            if self.headers.get("Origin") != origin:
                return self.reply(403, "Cross-site POST form submissions are forbidden")
            admin = {name: fields.get(f"{name}/{FORM}", "") for name in ADMIN_FIELDS}
            docker.generated |= {admin["password"]} - {""}
            valid = (
                all(admin.values())
                and "@" in admin["email"]
                and len(admin["password"]) >= 8
                and admin["passphrase"] == stack.secrets["ADMIN_PASSPHRASE"]
                and fields.get(HIDDEN[0]) == HIDDEN[1]
            )
            if not valid or docker.install != 303:
                # The page again, with what is wrong.
                return self.reply(200 if docker.install == 303 else docker.install, f"refused {docker.leak()}")
            stack.admin = admin
            stack.passed.add("install")
            self.reply(303, Location="/")

    server = ThreadingHTTPServer(("127.0.0.1", port), App)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server


# --- Running the script -----------------------------------------------------------------------------------------------


class Checker:
    """Runs check_stack.py in a copy of the docker folder, where the developer has secrets of their own."""

    def __init__(self, tmp_path: Path) -> None:
        self.checkout = tmp_path.resolve() / "checkout"
        self.secrets = self.checkout / "docker" / "secrets"
        self.tmp = tmp_path.resolve() / "tmp"
        self.bin = tmp_path / "bin"
        shutil.copytree(DOCKER_DIR, self.checkout / "docker", ignore=shutil.ignore_patterns("models", "secrets"))
        for folder in (self.secrets, self.tmp, self.bin):
            folder.mkdir()
        for name in SECRETS:
            (self.secrets / name).write_text(f"developer-{name}")
            (self.secrets / name).chmod(0)  # Reading or writing it fails.
        self.docker = Docker(self.checkout, self.tmp)
        self.process: subprocess.Popen[str] | None = None
        docker = self.docker

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                request = json.loads(self.rfile.readline())
                try:
                    result = docker.call(**request)
                except Exception:
                    docker.problems.append(traceback.format_exc())
                    result = 1, "", "the stand-in docker failed"
                try:
                    self.wfile.write(json.dumps(result).encode())
                except OSError:
                    pass  # The script stopped the call.

        self.control = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.control.daemon_threads = True
        threading.Thread(target=self.control.serve_forever, args=(0.01,), daemon=True).start()
        (self.bin / "client.py").write_text(CLIENT)
        client = [sys.executable, "-I", "-S", str(self.bin / "client.py"), str(self.control.server_address[1])]
        (self.bin / "docker").write_text(f'#!/bin/sh\nexec {shlex.join(client)} "$@"\n')
        (self.bin / "docker").chmod(0o755)

    def start(self, *options: str) -> subprocess.Popen[str]:
        assert (self.checkout / "docker" / "check_stack.py").is_file(), "docker/check_stack.py is not implemented"
        self.process = subprocess.Popen(
            # -S: only the standard library.
            [sys.executable, "-S", "docker/check_stack.py", *options],
            cwd=self.checkout,
            env=DEVELOPER | {"PATH": str(self.bin), "HOME": str(self.tmp.parent), "TMPDIR": str(self.tmp)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        return self.process

    def finish(self) -> str:
        """The output of the script, after the checks that hold however it ends."""
        assert self.process
        output, _ = self.process.communicate(timeout=30)
        assert self.docker.problems == [], output
        assert [secret for secret in self.docker.generated if secret in output] == [], output
        assert "Traceback" not in output
        assert list(self.tmp.iterdir()) == [], "the temporary folder is left"
        if not self.docker.down_fails:
            assert self.docker.stacks == {}, "containers or volumes are left"
        return output

    def run(self, *options: str) -> tuple[int, str]:
        process = self.start(*options)
        output = self.finish()
        return process.returncode, output

    def close(self) -> None:
        self.docker.release.set()
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.communicate()
        for server in [self.control, *(stack.app for stack in self.docker.stacks.values() if stack.app)]:
            server.shutdown()
            server.server_close()


@pytest.fixture
def checker(tmp_path: Path) -> Iterator[Checker]:
    checker = Checker(tmp_path)
    yield checker
    checker.close()


def _free_port() -> int:
    with socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler) as server:
        return server.server_address[1]


# --- Tests ------------------------------------------------------------------------------------------------------------


def test_checks_the_images_and_a_new_and_an_older_database(checker: Checker) -> None:
    """Criteria 2, 3, 4 and 5."""
    port = _free_port()

    code, output = checker.run("--port", str(port))

    docker = checker.docker
    assert code == 0, output
    assert docker.image_checks == {(image, tool) for image in IMAGES for tool in ("id", "find")} | {(BACKEND, "python")}
    assert [stack.has_old_rows for stack in docker.runs] == [False, True]
    assert [HTTP_CHECKS - stack.passed for stack in docker.runs] == [set(), set()]
    assert docker.ports == {port}
    words = {word for argv in docker.calls for word in argv}
    assert [word for word in words if word == "annotation" or "lang3s-models" in word] == []
    # The developer's own secrets are as they were.
    assert {file.name for file in checker.secrets.iterdir()} == set(SECRETS)
    for file in checker.secrets.iterdir():
        file.chmod(0o600)
        assert file.read_text() == f"developer-{file.name}"


@pytest.mark.parametrize(
    ("broken", "named"),
    [
        pytest.param({"uids": {FRONTEND: "0"}}, ["lang3s-frontend", "root"], id="root"),
        pytest.param({"env_files": {POSTGRES: "/srv/.env"}}, ["lang3s-postgres", "/srv/.env"], id="env"),
        pytest.param(
            {"env_files": {BACKEND: "/app/.env.local"}}, ["lang3s-backend", "/app/.env.local"], id="env-local"
        ),
        pytest.param({"cuda_package": "nvidia-cublas-cu13"}, ["lang3s-backend", "nvidia-cublas-cu13"], id="cuda"),
        pytest.param({"torch_cuda": "13.0"}, ["lang3s-backend", "torch"], id="cuda-torch"),
        *(
            pytest.param({"crash": tool}, ["lang3s-backend", "exec format error"], id=f"{tool}-crashes")
            for tool in ("id", "find", "python")
        ),
    ],
)
def test_a_bad_image_fails_the_run(checker: Checker, broken: dict[str, Any], named: list[str]) -> None:
    """Criterion 5."""
    vars(checker.docker).update(broken)

    code, output = checker.run()

    assert code == 1, output
    assert [word for word in named if word not in output] == [], output


@pytest.mark.parametrize(
    ("broken", "named"),
    [
        pytest.param({"up_fails": "new"}, ["didn't complete"], id="up"),
        pytest.param({"up_fails": "old"}, ["didn't complete"], id="up-older-database"),
        # The first error is the one to show.
        pytest.param({"up_fails": "new", "down_fails": True}, ["didn't complete"], id="up-and-down"),
        pytest.param({"health": 503}, ["/api/py/health", "503"], id="health"),
        pytest.param({"first_page": "/auth"}, ["/install", "/auth"], id="first-page"),
        # A form with a mistake is answered with the page again.
        pytest.param({"install": 200}, ["/install", "200"], id="install"),
        pytest.param({"api": 500}, ["/api/py/doc", "500"], id="api"),
        # The session token is hidden whatever the cookie's name looks like, and also without the cookie's URL encoding.
        pytest.param(
            {"api": 500, "session_cookie": "__Secure-Better-Auth.Session_token"}, ["/api/py/doc"], id="cookie-name"
        ),
        pytest.param({"api": 500, "token_end": "+/="}, ["/api/py/doc"], id="encoded-token"),
        pytest.param({"api_without_token": 200}, ["/api/py/doc", "200"], id="api-without-token"),
        pytest.param({"crash": "load"}, ["psql: error"], id="load-fails"),
        pytest.param({"head": OLD_REVISION}, [OLD_REVISION], id="old-database-is-not-older"),
        pytest.param({"upgraded_revision": "0050_middle"}, ["0050_middle", NEW_REVISION], id="revision"),
        pytest.param({"lost": "documents\nkb_entities\n"}, ["documents", "kb_entities"], id="lost-rows"),
        pytest.param({"crash": "compare"}, ["psql: error"], id="compare-fails"),
    ],
)
def test_a_failing_stack_fails_the_run_and_shows_its_logs(
    checker: Checker, broken: dict[str, Any], named: list[str]
) -> None:
    """Criteria 2, 4 and 6. `finish` checks that no secret is shown, although the errors and logs have all of them."""
    vars(checker.docker).update(broken)

    code, output = checker.run()

    assert code == 1, output
    assert checker.docker.generated, "the stand-in had no secrets to show"
    assert [line for line in (*named, LOG_LINE, PS_LINE) if line not in output] == [], output


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGINT])
def test_an_interrupted_run_cleans_up(checker: Checker, sent: signal.Signals) -> None:
    checker.docker.up_hangs = True
    process = checker.start()
    assert checker.docker.hanging.wait(20), "the stack was not started"

    process.send_signal(sent)

    checker.finish()
    assert process.returncode != 0
    assert any("down" in argv for argv in checker.docker.calls)
