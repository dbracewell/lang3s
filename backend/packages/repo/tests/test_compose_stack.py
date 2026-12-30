"""Story 187-compose-stack: the Compose files that run Lang3s.

`docker/compose.yaml` is the whole app, `docker/compose.build.yaml` an override that builds the images from this
checkout, and `docker/compose.dev.yaml` only the database and Redis, for `pnpm dev`. `docker/compose.ci.yaml` (story
188-image-ci) is a second override, for checking the built images without the models image.

The tests check what Compose computes from them (`docker compose config`), which needs no Docker daemon and no secret
files. What only a running stack shows (criteria 1 and 2, certificates, forged headers, real restarts) is checked by
hand.
"""

import contextlib
import copy
import functools
import ipaddress
import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

REPO = Path(__file__).resolve().parents[4]
STACK = ("compose.yaml",)
BUILD = ("compose.yaml", "compose.build.yaml")
CI = (*BUILD, "compose.ci.yaml")
DEV = ("compose.dev.yaml",)

LAN = {"LANG3S_LAN_ADDRESS": "192.168.1.20"}
EXTRA = {"LANG3S_EXTRA_ADDRESS": "10.8.0.1"}
DOMAIN = {"LANG3S_DOMAIN": "lang3s.example.com"}
PORTS = {"LANG3S_HTTP_PORT": "8080", "LANG3S_HTTPS_PORT": "8443"}


def _docker_compose(*args: str, settings: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Runs `docker compose` with only `settings`, and what Docker needs to find its plugins, in the environment."""
    env = {name: os.environ[name] for name in ("PATH", "HOME", "DOCKER_CONFIG") if name in os.environ}
    return subprocess.run(
        ["docker", "compose", *args],
        env=env | (settings or {}),
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


@functools.cache
def _has_docker_compose() -> bool:
    try:
        return _docker_compose("version").returncode == 0
    except FileNotFoundError:
        return False


@pytest.fixture(autouse=True)
def _require_docker_compose() -> None:
    if not _has_docker_compose():
        if os.environ.get("CI"):
            pytest.fail("docker compose is not installed, and CI must run these tests")
        pytest.skip("docker compose is not installed")


@functools.cache
def _cached_config(files: tuple[str, ...], settings: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    paths = [REPO / "docker" / name for name in files]
    for path in paths:
        assert path.is_file(), f"docker/{path.name} is not implemented"
    options = [option for path in paths for option in ("--file", str(path))]
    # An explicit env file, so that no developer's .env is read.
    result = _docker_compose("--env-file", os.devnull, *options, "config", "--format", "json", settings=dict(settings))
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _config(files: tuple[str, ...], settings: dict[str, str] | None = None) -> dict[str, Any]:
    """The configuration that Compose computes from the files with these settings."""
    return copy.deepcopy(_cached_config(files, tuple(sorted((settings or {}).items()))))


type Directives = list[tuple[list[str], Directives]]


def _parse_caddyfile(lines: Iterator[str]) -> Directives:
    """The words of each directive, without comments, and the directives in its block."""
    directives: Directives = []
    for line in lines:
        words = re.sub(r"(^|\s)#.*", "", line).split()
        if words == ["}"]:
            break
        if words and words[-1] == "{":
            directives.append((words[:-1], _parse_caddyfile(lines)))
        elif words:
            directives.append((words, []))
    return directives


def _caddyfile(config: dict[str, Any]) -> str:
    [mount] = config["services"]["proxy"]["configs"]
    # Compose writes a single $ as $$.
    return config["configs"][mount["source"]]["content"].replace("$$", "$")


def _environment(config: dict[str, Any], service: str) -> dict[str, str | None]:
    return config["services"][service].get("environment") or {}


def _published(config: dict[str, Any]) -> dict[str, set[tuple[str, int]]]:
    """The host port and container port of every published port, by service."""
    return {
        name: {(port["published"], port["target"]) for port in service["ports"]}
        for name, service in config["services"].items()
        if service.get("ports")
    }


# --- Criterion 4: only the proxy can be reached -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "http", "https"),
    [pytest.param({}, "80", "443", id="default"), pytest.param(PORTS, "8080", "8443", id="other-ports")],
)
def test_only_the_proxy_publishes_ports(settings: dict[str, str], http: str, https: str) -> None:
    config = _config(STACK, settings)

    assert _published(config) == {"proxy": {(http, 80), (https, 443)}}
    addresses = {port.get("host_ip") or "0.0.0.0" for port in config["services"]["proxy"]["ports"]}
    assert addresses <= {"0.0.0.0", "::"}, "the proxy must be reachable at the LAN address"
    assert [name for name, service in config["services"].items() if service.get("network_mode") == "host"] == []


def test_only_the_proxy_and_the_api_are_on_a_network_with_an_outside() -> None:
    """The proxy's ports are not published without one, and the API needs one to reach an LLM endpoint."""
    config = _config(STACK)
    internal = {name for name, network in config["networks"].items() if network.get("internal")}

    outside = {
        name
        for name, service in config["services"].items()
        if service.get("network_mode", "none") != "none" or set(service.get("networks") or {}) - internal
    }

    assert outside == {"proxy", "api"}


# --- Criterion 3: start order -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("service", "dependency", "condition"),
    [
        ("api", "migrate", "service_completed_successfully"),
        ("api", "models", "service_completed_successfully"),
        ("annotation", "migrate", "service_completed_successfully"),
        ("annotation", "models", "service_completed_successfully"),
        ("migrate", "database", "service_healthy"),
    ],
)
def test_services_wait_for_what_they_need(service: str, dependency: str, condition: str) -> None:
    depends_on = _config(STACK)["services"][service].get("depends_on") or {}

    assert dependency in depends_on
    assert depends_on[dependency]["condition"] == condition
    assert depends_on[dependency].get("required", True), "an optional dependency may fail"


def test_restart_policies() -> None:
    services = _config(STACK)["services"]

    assert {name: services[name].get("restart", "no") for name in ("migrate", "models")} == {
        "migrate": "no",
        "models": "no",
    }
    # The worker exits with code 0 when its models fail to load, which "on-failure" ignores.
    assert services["annotation"].get("restart") in ("always", "unless-stopped")


# --- Criterion 7: secrets ---------------------------------------------------------------------------------------------

SECRETS = {"POSTGRES_PASSWORD", "DATABASE_URL", "BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY", "AGENT_API_KEY"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(
            STACK,
            {
                "proxy": set(),
                "frontend": {"BETTER_AUTH_SECRET", "ADMIN_PASSPHRASE", "SYSTEM_KEY"},
                "api": {"DATABASE_URL", "SYSTEM_KEY", "AGENT_API_KEY"},
                "annotation": {"DATABASE_URL"},
                "migrate": {"DATABASE_URL"},
                "models": set(),
                "database": {"POSTGRES_PASSWORD"},
                "redis": set(),
            },
            id="stack",
        ),
        pytest.param(DEV, {"database": {"POSTGRES_PASSWORD"}, "redis": set()}, id="dev"),
    ],
)
def test_each_service_gets_only_its_secrets_and_only_as_files(
    files: tuple[str, ...], expected: dict[str, set[str]]
) -> None:
    config = _config(files)

    mounted = {
        name: {
            # A target without a folder is a name in /run/secrets.
            str(Path("/run/secrets") / (secret.get("target") or secret["source"]))
            for secret in service.get("secrets") or []
        }
        for name, service in config["services"].items()
    }
    assert mounted == {name: {f"/run/secrets/{secret}" for secret in names} for name, names in expected.items()}
    assert [name for name, secret in config["secrets"].items() if not secret.get("file")] == []
    # Not even an empty one: it would win over the file.
    assert {name: SECRETS & set(_environment(config, name)) for name in expected} == {name: set() for name in expected}


# --- Criterion 5: addresses -------------------------------------------------------------------------------------------

ADDRESS_SETTINGS = [
    pytest.param({}, {"http://localhost:80"}, id="default"),
    pytest.param(
        dict.fromkeys(("LANG3S_LAN_ADDRESS", "LANG3S_EXTRA_ADDRESS", "LANG3S_DOMAIN"), ""),
        {"http://localhost:80"},
        id="empty",
    ),
    pytest.param(LAN, {"http://localhost:80", "http://192.168.1.20:80"}, id="lan"),
    pytest.param(EXTRA, {"http://localhost:80", "http://10.8.0.1:80"}, id="extra"),
    pytest.param(DOMAIN, {"http://localhost:80", "https://lang3s.example.com:443"}, id="domain"),
    pytest.param(
        LAN | EXTRA | DOMAIN | PORTS,
        {
            "http://localhost:8080",
            "http://192.168.1.20:8080",
            "http://10.8.0.1:8080",
            "https://lang3s.example.com:8443",
        },
        id="all-on-other-ports",
    ),
]


def _with_port(origin: str) -> str:
    url = urlsplit(origin.strip())
    return f"{url.scheme}://{url.hostname}:{url.port or {'http': 80, 'https': 443}.get(url.scheme)}"


@pytest.mark.parametrize(("settings", "origins"), ADDRESS_SETTINGS)
def test_the_frontend_accepts_exactly_the_configured_origins(settings: dict[str, str], origins: set[str]) -> None:
    environment = _environment(_config(STACK, settings), "frontend")

    # The frontend ignores empty entries.
    entries = [entry for entry in (environment.get("ALLOWED_ORIGINS") or "").split(",") if entry.strip()]
    assert {_with_port(entry) for entry in entries} == origins
    assert "ORIGIN" not in environment, "the frontend refuses to start with both"


@pytest.mark.parametrize(("settings", "origins"), ADDRESS_SETTINGS)
def test_the_proxy_serves_http_everywhere_and_https_only_at_the_domain(
    settings: dict[str, str], origins: set[str]
) -> None:
    config = _config(STACK, settings)
    environment = _environment(config, "proxy")
    sites = [" ".join(words) for words, _ in _parse_caddyfile(iter(_caddyfile(config).splitlines())) if words]

    addresses = re.sub(r"\{\$(\w+)\}", lambda match: environment.get(match[1]) or "", ", ".join(sites))

    # The proxy listens on the container's port 443, whatever the published port is.
    domains = {f"https://{urlsplit(origin).hostname}" for origin in origins if origin.startswith("https:")}
    assert {address.strip() for address in addresses.split(",")} == {"http://", *domains}
    # Compose recreates the proxy when its environment changes, but not when only the Caddyfile does.
    assert _caddyfile(config) == _caddyfile(_config(STACK))


def test_the_jwt_issuer_is_shared_and_independent_of_the_addresses() -> None:
    """Otherwise the API rejects every token, or a change of address ends all sessions."""
    configs = [_config(STACK, settings) for settings in ({}, LAN, DOMAIN, LAN | DOMAIN | PORTS)]

    issuers = {_environment(config, name).get("JWT_ISSUER") for config in configs for name in ("frontend", "api")}

    assert len(issuers) == 1
    assert all(issuers), "without a value, each side falls back to a different address"


# --- Criterion 6: the client address ----------------------------------------------------------------------------------


def _trusts(allowed: str, addresses: list[str]) -> bool:
    """Whether uvicorn, with this FORWARDED_ALLOW_IPS, trusts all these addresses and subnets."""
    if allowed == "*":
        return True
    trusted: list[ipaddress.IPv4Network] = []
    for entry in allowed.split(","):
        with contextlib.suppress(ValueError):  # uvicorn does not resolve names, such as "proxy".
            trusted.append(ipaddress.IPv4Network(entry.strip()))
    return bool(addresses) and all(
        any(ipaddress.IPv4Network(address).subnet_of(network) for network in trusted) for address in addresses
    )


def test_the_proxys_client_address_is_used() -> None:
    config = _config(STACK)
    proxy = config["services"]["proxy"]["networks"]
    allowed = _environment(config, "api").get("FORWARDED_ALLOW_IPS") or ""

    assert _environment(config, "frontend").get("ADDRESS_HEADER")
    shared = set(proxy) & set(config["services"]["api"]["networks"])
    assert shared, "the proxy cannot reach the API"
    for name in shared:
        fixed = (proxy[name] or {}).get("ipv4_address")
        pools = (config["networks"][name].get("ipam") or {}).get("config") or []
        addresses = [fixed] if fixed else [pool["subnet"] for pool in pools]
        assert _trusts(allowed, addresses), f"the API ignores the proxy's header on network {name}: {allowed!r}"


def test_the_proxy_overwrites_the_client_address_header() -> None:
    """Otherwise a client could choose the address that the rate limits count."""
    config = _config(STACK)
    header = (_environment(config, "frontend").get("ADDRESS_HEADER") or "").lower()

    def reverse_proxies(directives: Directives) -> Iterator[tuple[list[str], Directives]]:
        for words, block in directives:
            if words[:1] == ["reverse_proxy"]:
                yield words, block
            yield from reverse_proxies(block)

    proxies = list(reverse_proxies(_parse_caddyfile(iter(_caddyfile(config).splitlines()))))
    assert proxies
    for words, block in proxies:
        changes = [change[1:] for change, _ in block if change[0] == "header_up"]
        values = [value for name, *value in changes if name.lower().lstrip("+-?") == header]
        assert values == [["{remote_host}"]], words
        assert header in [name.lower() for name, *_ in changes], f"{words}: + adds a value and keeps the client's"


# --- Criterion 8: data survives `down` and `up` -----------------------------------------------------------------------


def test_data_is_on_named_volumes() -> None:
    config = _config(STACK)

    def volume(service: str, target: str) -> str | None:
        """The named volume at `target`. Bind mounts, anonymous volumes and missing mounts give None."""
        for mount in config["services"][service].get("volumes") or []:
            if mount["target"] == target and mount["type"] == "volume":
                return mount.get("source")
        return None

    filestore = {name: volume(name, "/filestore") for name in ("api", "annotation", "models")}
    volumes = {
        "database": volume("database", "/var/lib/postgresql/data"),
        "redis": volume("redis", "/data"),
        "frontend": volume("frontend", "/data"),
        "proxy": volume("proxy", "/data"),
        "api": filestore["api"],
    }
    assert [name for name, source in volumes.items() if source is None] == []
    assert len(set(volumes.values())) == len(volumes), "each has a volume of its own"
    assert len(set(filestore.values())) == 1, filestore


def test_redis_writes_every_change_to_its_volume() -> None:
    """Its default snapshots can be minutes old when it is killed, which would lose queued jobs."""
    assert "--appendonly yes" in " ".join(_config(STACK)["services"]["redis"].get("command") or [])


# --- Running from a checkout ------------------------------------------------------------------------------------------


def test_build_override_builds_our_images_from_the_repo_root() -> None:
    config = _config(BUILD)
    builds = {name: service["build"] for name, service in config["services"].items() if service.get("build")}

    assert {name: Path(build["context"]).resolve() for name, build in builds.items()} == dict.fromkeys(
        ("api", "annotation", "migrate", "frontend", "database"), REPO
    )
    dockerfiles = {name: Path(build["context"], build["dockerfile"]) for name, build in builds.items()}
    assert [f"{name}: {path}" for name, path in dockerfiles.items() if not path.is_file()] == []


def test_ci_override_only_leaves_out_annotation_and_the_models_image() -> None:
    """Story 188-image-ci, criterion 3."""
    config, build = _config(CI), _config(BUILD)
    models = config["services"].pop("models")
    for name in ("annotation", "models"):
        del build["services"][name]

    assert config == build
    assert "lang3s-models" not in models["image"]
    if models.get("pull_policy") == "never":  # As in the build override, so it has to be an image that is built here.
        assert models["image"] in {service["image"] for service in build["services"].values() if service.get("build")}
    assert models.get("restart", "no") == "no", "api waits for it to end"


def test_dev_stack_is_local_and_separate() -> None:
    config = _config(DEV)

    assert _published(config) == {"database": {("5432", 5432)}, "redis": {("6379", 6379)}}
    ports = [port for service in config["services"].values() for port in service["ports"]]
    assert {port.get("host_ip") for port in ports} == {"127.0.0.1"}
    assert config["name"] != _config(STACK)["name"], "with one project name, both stacks would share their volumes"
