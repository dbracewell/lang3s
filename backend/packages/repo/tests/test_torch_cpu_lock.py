"""Lockfile guards: Linux installs a CPU build of torch and no CUDA packages."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_LOCKFILE = REPO_ROOT / "backend" / "uv.lock"

SYS_PLATFORM_CLAUSE = re.compile(r"sys_platform (?P<op>==|!=) '(?P<value>[^']+)'")


@pytest.fixture(scope="module")
def locked_packages() -> list[dict[str, Any]]:
    return tomllib.loads(BACKEND_LOCKFILE.read_text(encoding="utf-8"))["package"]


def _marker_allows(marker: str, sys_platform: str) -> bool:
    """Whether an and/or marker can hold on a platform. Clauses on other variables count as true."""
    return any(
        all(
            (clause["value"] == sys_platform) == (clause["op"] == "==")
            for clause in SYS_PLATFORM_CLAUSE.finditer(alternative)
        )
        for alternative in marker.split(" or ")
    )


def _torch_entries(packages: list[dict[str, Any]], sys_platform: str) -> list[dict[str, Any]]:
    """The locked torch entries for a platform. An entry without resolution markers applies everywhere."""
    entries = [
        package
        for package in packages
        if package["name"] == "torch"
        and (
            "resolution-markers" not in package
            or any(_marker_allows(marker, sys_platform) for marker in package["resolution-markers"])
        )
    ]
    assert entries, f"uv.lock has no torch entry for {sys_platform}"
    return entries


def test_linux_locks_cpu_torch_for_amd64_and_arm64(locked_packages: list[dict[str, Any]]) -> None:
    entries = _torch_entries(locked_packages, "linux")

    versions = [entry["version"] for entry in entries]
    assert all(version.endswith("+cpu") for version in versions), f"Linux locks a non-CPU torch build: {versions}"

    wheels = [wheel["url"].rsplit("/", 1)[-1] for entry in entries for wheel in entry.get("wheels", [])]
    for arch in ("x86_64", "aarch64"):
        assert any("-cp312-cp312-manylinux" in wheel and wheel.endswith(f"_{arch}.whl") for wheel in wheels), (
            f"no cp312 manylinux {arch} wheel for the Linux torch: {wheels}"
        )


def test_no_cuda_packages_are_locked(locked_packages: list[dict[str, Any]]) -> None:
    cuda = sorted(package["name"] for package in locked_packages if package["name"].startswith(("nvidia-", "cuda-")))
    assert not cuda, f"uv.lock contains CUDA packages: {cuda}"


def test_linux_and_macos_lock_the_same_torch_version(locked_packages: list[dict[str, Any]]) -> None:
    linux, macos = (
        {entry["version"].split("+", 1)[0] for entry in _torch_entries(locked_packages, sys_platform)}
        for sys_platform in ("linux", "darwin")
    )
    assert linux == macos
