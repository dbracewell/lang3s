#!/usr/bin/env python3
"""Check a release and make its files. Needs only Python, and Docker for `check`.

.github/workflows/release.yml runs these commands. The version is the one in the root package.json:

  check      Prints the version, or says why it cannot be released.
  notes      Prints the section of the version in CHANGELOG.md.
  files      Writes install.sh, compose.yaml and SHA256SUMS for the version.
  is-latest  Reads the release tags from the standard input, and prints whether this is the newest final release.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COMPOSE_FILE = HERE / "compose.yaml"
INSTALL_SCRIPT = HERE / "install.sh"

NUMBER = r"(?:0|[1-9][0-9]*)"
FINAL_VERSION = rf"({NUMBER})\.({NUMBER})\.({NUMBER})"
PRE_RELEASE_PART = rf"(?:{NUMBER}|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
# Without build metadata, because "+" is not allowed in the tag of an image.
VERSION = rf"{FINAL_VERSION}(?:-{PRE_RELEASE_PART}(?:\.{PRE_RELEASE_PART})*)?"

OWNER = r"[A-Za-z0-9-]+"
REPOSITORY = rf"{OWNER}/[A-Za-z0-9._-]+"

# Our images in compose.yaml, each with the setting that holds its version.
IMAGE_SETTINGS = {
    "backend": "LANG3S_VERSION",
    "frontend": "LANG3S_VERSION",
    "models": "LANG3S_MODELS_VERSION",
    "postgres": "LANG3S_VERSION",
}
PLATFORMS = ("linux/amd64", "linux/arm64")
DOCKER_TIMEOUT = 60  # Seconds.


class ReleaseError(Exception):
    """This cannot be released. The message says why."""


def read_version() -> str:
    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8")).get("version")
    if not isinstance(version, str) or not re.fullmatch(VERSION, version):
        raise ReleaseError(f"the version in package.json is {version!r}, not one such as 1.2.0 or 1.2.0-rc.1")
    return version


def read_notes(version: str) -> str:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    # The heading may go on after the version, for example with a date.
    heading = rf"^## {re.escape(version)}(?:[ \t][^\n]*)?(?:\n|\Z)"
    section = re.search(rf"{heading}(.*?)(?=^## |\Z)", changelog, re.MULTILINE | re.DOTALL)
    notes = section[1].strip() if section else ""
    if not notes:
        raise ReleaseError(f'CHANGELOG.md has no text under a heading "## {version}". Describe the release there.')
    return notes


def read_models_version(compose: str) -> str:
    default = re.search(r"\$\{LANG3S_MODELS_VERSION:-([^}\s]+)\}", compose)
    if not default:
        raise ReleaseError("compose.yaml has no default for LANG3S_MODELS_VERSION")
    return default[1]


def image_prefix(owner: str) -> str:
    # The names of images have to be lowercase.
    return f"ghcr.io/{owner.lower()}/lang3s"


# --- check ------------------------------------------------------------------------------------------------------------


def check_models(owner: str) -> None:
    """Checks that users can download the models image, so without the login of this machine."""
    image = f"{image_prefix(owner)}-models:{read_models_version(COMPOSE_FILE.read_text(encoding='utf-8'))}"
    with tempfile.TemporaryDirectory(prefix="lang3s-release-") as no_login:
        try:
            result = subprocess.run(
                ["docker", "manifest", "inspect", image],
                env=os.environ | {"DOCKER_CONFIG": no_login},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=DOCKER_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ReleaseError(f"cannot run docker: {error}") from None
    if result.returncode != 0:
        raise ReleaseError(
            f"{image} cannot be downloaded without signing in: {result.stderr.strip()}\n"
            'Publish it (see "Models image" in backend/README.md), and make its package on GitHub public.'
        )
    # An image for a single platform has no list of manifests.
    platforms = [entry.get("platform", {}) for entry in json.loads(result.stdout).get("manifests", [])]
    published = {f"{platform.get('os')}/{platform.get('architecture')}" for platform in platforms}
    if missing := [platform for platform in PLATFORMS if platform not in published]:
        raise ReleaseError(
            f"{image} is not published for {' and '.join(missing)}.\n"
            'Publish a new version for both platforms (see "Models image" in backend/README.md), and name it in '
            "docker/compose.yaml."
        )


def check(owner: str, tag: str | None) -> str:
    if not re.fullmatch(OWNER, owner):
        raise ReleaseError(f"{owner!r} is not the name of an owner on GitHub")
    version = read_version()
    if tag is not None and tag != f"v{version}":
        raise ReleaseError(f"the tag is {tag!r}, but the version in package.json needs the tag v{version}")
    read_notes(version)
    check_models(owner)
    return version


# --- files ------------------------------------------------------------------------------------------------------------


def pin_images(compose: str, owner: str, version: str) -> str:
    """Names the exact version of each of our images, and leaves the rest of the file as it is."""
    models_version = read_models_version(compose)
    for part, setting in IMAGE_SETTINGS.items():
        exact = f"{image_prefix(owner)}-{part}:{models_version if part == 'models' else version}"
        reference = rf"^( *image: )ghcr\.io/[^/\s]+/lang3s-{part}:\$\{{{setting}:-[^}}\s]+\}}$"
        compose, count = re.subn(reference, rf"\g<1>{exact}", compose, flags=re.MULTILINE)
        if count != 1:
            raise ReleaseError(f"compose.yaml names the {part} image {count} times in the expected form, not once")
    if variable := re.search(r"^ *image:.*\$\{.*$", compose, re.MULTILINE):
        raise ReleaseError(f"compose.yaml still has an image without an exact version: {variable[0].strip()}")
    return compose


def fill_install_script(script: str, repository: str, version: str) -> str:
    for placeholder, value in {"@REPOSITORY@": repository, "@VERSION@": version}.items():
        if placeholder not in script:
            raise ReleaseError(f"install.sh does not contain {placeholder}")
        script = script.replace(placeholder, value)
    return script


def write_files(repository: str, out: Path) -> None:
    # The name goes into a shell script, so nothing else may be in it.
    if not re.fullmatch(REPOSITORY, repository):
        raise ReleaseError(f"{repository!r} is not a repository on GitHub, such as owner/name")
    version = read_version()
    owner = repository.partition("/")[0]
    # As bytes, so that no line ending changes.
    files = {
        "compose.yaml": pin_images(COMPOSE_FILE.read_bytes().decode(), owner, version).encode(),
        "install.sh": fill_install_script(INSTALL_SCRIPT.read_bytes().decode(), repository, version).encode(),
    }
    sums = "".join(f"{hashlib.sha256(content).hexdigest()}  {name}\n" for name, content in files.items())
    out.mkdir(parents=True, exist_ok=True)
    for name, content in (files | {"SHA256SUMS": sums.encode()}).items():
        (out / name).write_bytes(content)
    (out / "install.sh").chmod(0o755)


# --- is-latest --------------------------------------------------------------------------------------------------------


def final_version(version: str) -> tuple[int, ...] | None:
    """The numbers of a final release, or None for anything else."""
    match = re.fullmatch(FINAL_VERSION, version)
    return tuple(int(number) for number in match.groups()) if match else None


def is_latest(tags: list[str]) -> bool:
    this = final_version(read_version())
    if this is None:
        return False
    others = [final_version(tag[1:]) for tag in tags if tag.startswith("v")]
    return all(other <= this for other in others if other)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a release and make its files.")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check", help="print the version, or say why it cannot be released")
    check_parser.add_argument("--owner", required=True, help="owner of the images on GitHub")
    check_parser.add_argument("--tag", help="the tag of the release, which has to match the version")
    commands.add_parser("notes", help="print the release notes")
    files_parser = commands.add_parser("files", help="write the files of the release")
    files_parser.add_argument("--repository", required=True, help="repository on GitHub, as OWNER/NAME")
    files_parser.add_argument("--out", required=True, type=Path, help="folder for the files")
    commands.add_parser("is-latest", help="read tags, and print whether this is the newest final release")
    args = parser.parse_args()

    try:
        if args.command == "check":
            print(check(args.owner, args.tag))
        elif args.command == "notes":
            print(read_notes(read_version()))
        elif args.command == "files":
            write_files(args.repository, args.out)
        else:
            print(str(is_latest(sys.stdin.read().split())).lower())
    except (ReleaseError, OSError, ValueError) as error:  # ValueError: a file or an answer that is not JSON.
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
