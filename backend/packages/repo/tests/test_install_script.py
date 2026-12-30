"""Story 191-install-script: `docker/install.sh`, as a release publishes it.

The script runs in an empty home folder, with stand-ins for the programs that look at the machine, the network or
Docker. The installation itself (real images, containers that read the secrets) is checked by hand.
"""

import contextlib
import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest

REPO = Path(__file__).resolve().parents[4]
REPOSITORY = "Example-Org/Renamed.App"
DOWNLOADS = f"https://github.com/{REPOSITORY}/releases/download"
RANDOM_SECRETS = ("POSTGRES_PASSWORD", "BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY")
SECRETS = {*RANDOM_SECRETS, "DATABASE_URL", "AGENT_API_KEY"}
LAN = "192.168.1.20"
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
    "fails": "",  # The command of docker compose that fails.
    "ip": f"1.1.1.1 via 192.168.1.1 dev eth0 src {LAN} uid 1000 \n    cache \n",
    "route": "   route to: default\ndestination: default\n  interface: en0\n      flags: <UP,GATEWAY,DONE,STATIC>\n",
    "ipconfig": {"en0": LAN},
}

# Every stand-in is this program under another name. They answer like the real ones, as far as a script may ask.
STAND_IN = r"""
import json, os, re, sys
from pathlib import Path
from urllib.parse import urlsplit

here, name, args = Path(__file__).parent, Path(__file__).name, sys.argv[1:]
machine = json.loads((here / "machine.json").read_text())


def log(file, entry):
    with (here / file).open("a") as out:
        out.write(json.dumps(entry) + "\n")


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
    log("compose.log", {
        "command": words[0],
        "options": words[1:],
        "file": str(Path(file).resolve()),
        "found": Path(file).is_file(),
        "project": project,
        "profiles": last("--profile") or os.environ.get("COMPOSE_PROFILES") or "",
        "settings": {key: value for key, value in settings.items() if value},
        "secrets": sorted(file.name for file in secrets.iterdir()) if secrets.is_dir() else [],
    })
    if words[0] == machine["fails"]:
        sys.exit("dependency failed to start: container lang3s-app-api-1 is unhealthy")


def docker():
    # Like a program that asks something. The script itself may be on the standard input.
    if not sys.stdin.isatty():
        sys.stdin.read()
    no_daemon = "failed to connect to the docker API at unix:///var/run/docker.sock: is the daemon running?"
    if args[:1] == ["compose"]:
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
        names = [word for word in args[2:] if word in machine["volumes"]]
        if not names:
            sys.exit("Error response from daemon: get " + args[-1] + ": no such volume")
        fill({"Name": names[0]}, json.dumps([{"Name": name} for name in names]))
    elif args[:2] == ["volume", "ls"]:
        # Unless it is an expression with ^ and $, the filter also finds longer names.
        filters = re.findall(r"name=(\S+)", " ".join(args))
        names = [name for name in machine["volumes"] if all(re.search(text, name) for text in filters)]
        plain = "-q" in args or "--quiet" in args or any("{{" in arg for arg in args)
        lines = names if plain else ["DRIVER    VOLUME NAME", *("local     " + name for name in names)]
        print("".join(line + "\n" for line in lines), end="")
    else:
        sys.exit("docker: unknown command: docker " + " ".join(args))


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
            code = machine["busy"].get(str(port), 7)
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
    {"docker": docker, "curl": curl, "df": df}.get(name, network)()
"""
STAND_INS = ("docker", "curl", "df", "uname", "ip", "route", "ipconfig", "sudo")

# What a script may expect on every machine.
SHELL_TOOLS = (
    "awk basename bash cat chmod cmp cp cut date dd dirname env expr false find grep head id ln ls mkdir mktemp mv od "
    "printf rm rmdir sed sh sleep sort stty tail tee test touch tr true tty uniq wc xargs"
).split()
SHA_TOOLS = ("sha256sum", "shasum")  # Each run has only one of them.


@pytest.fixture(scope="module")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The stand-ins, and wrappers that record the arguments of the real tools.

    The tests link to these files, because macOS checks every new program, which is slow.
    """
    folder = tmp_path_factory.mktemp("programs")
    contents = {name: f"#!{sys.executable} -IS\n{STAND_IN}" for name in STAND_INS}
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
        for program in programs.iterdir():
            if program.name not in SHA_TOOLS:
                (self.bin / program.name).hardlink_to(program)

    def serve(self, version: str) -> bytes:
        """Publishes another release, and returns its compose.yaml."""
        served = self.bin / "served" / f"v{version}"
        shutil.copytree(self.release, served)
        content = (served / "compose.yaml").read_bytes()
        changed = content + b"# Another release.\n"
        (served / "compose.yaml").write_bytes(changed)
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

    def secret(self, name: str) -> str:
        return (self.folder / "secrets" / name).read_text()

    def assert_refuses(self, *args: str, **options: Any) -> str:
        """Checks that the script does nothing but say why, and returns what it says."""
        before = self.files()
        result = self.install(*args, **options)
        assert result.returncode != 0, result.stdout
        assert result.stderr.strip()
        assert self.files() == before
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


@pytest.fixture
def machine(tmp_path: Path, release: Path, programs: Path) -> Machine:
    return Machine(tmp_path, release, programs)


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


@pytest.mark.parametrize(("name", "content"), [("compose.yaml", "name: mine\n"), (".env", "LANG3S_HTTP_PORT=8080\n")])
def test_does_not_replace_the_files_of_an_installation(machine: Machine, name: str, content: str):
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


def test_variables_of_the_user_change_nothing(machine: Machine):
    """Compose prefers them to the .env file, so the next start without them would run something else."""
    env = {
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

    machine.assert_installs(env=env)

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
    machine: Machine, *args: str, typed: str | None
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Runs the script like `curl ... | sh` in a terminal. Types once the terminal does not echo, or never.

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
    hidden = False
    with machine.script.open() as script:
        call = machine.start("-c", TERMINAL, "sh", "sh", "-s", "--", *args, stdin=script, preexec_fn=attach)
        with subprocess.Popen(**call) as process:
            try:
                deadline = time.monotonic() + TIMEOUT
                while typed is not None and not hidden and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                    hidden = not _echoes(master)
                if typed is not None and hidden:
                    os.write(master, typed.encode())
                stdout, stderr = process.communicate(timeout=TIMEOUT)
            finally:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                os.close(slave)
                watcher.join(TIMEOUT)
                os.close(master)
    assert typed is None or hidden, f"never asked for the key: {stderr}"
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
