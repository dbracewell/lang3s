#!/usr/bin/env python3
"""Build the models image from the maintainer's filestore. Needs only Python and Docker.

Writes MODELS.md from licenses.json, and passes its Hugging Face revisions to the Dockerfile.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LICENSE_TEXTS = HERE / "LICENSES"

# The Dockerfile copies exactly these files. Change both together.
REQUIRED_FILES = [
    "models/embedding/README.md",
    "models/embedding/config.json",
    "models/embedding/model.safetensors",
    "models/embedding/nli_compressed.pt",
    "models/embedding/tokenizer.json",
    "models/embedding/tokenizer_config.json",
    "models/adapters/phrase_chunk/README.md",
    "models/adapters/phrase_chunk/phrase_chunk.config.json",
    "models/adapters/phrase_chunk/phrase_chunk_head.pt",
    "models/adapters/event_trigger/event_trigger.config.json",
    "models/adapters/event_trigger/event_trigger_head.pt",
]
CUSTOM_MODELS = ["embedding", "phrase_chunk", "event_trigger"]
# Each model's build argument for its revision.
HUGGING_FACE_MODELS = {
    "knowledgator/gliner-bi-base-v2.0": "GLINER_REVISION",
    "BAAI/bge-small-en-v1.5": "BGE_REVISION",
    "biu-nlp/f-coref": "FCOREF_REVISION",
}


def image_tag(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", value):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not an image tag: up to 128 letters, digits, '_', '.' and '-', not starting with '.' or '-'"
        )
    return value


def entry_problems(entry: dict[str, Any], keys: list[str], prefix: str = "") -> list[str]:
    return [f"{prefix}{key} is missing" for key in keys if not str(entry.get(key) or "").strip()]


def license_file_problems(entry: dict[str, Any], prefix: str = "") -> list[str]:
    name = entry.get("license_file")
    if isinstance(name, str) and Path(name).name == name and (LICENSE_TEXTS / name).is_file():
        return []
    return [f"{prefix}license_file must name a file in docker/models/LICENSES, not {name!r}"]


def made_from(model: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """What a custom model is made from: the key in licenses.json, the role shown in MODELS.md, and the entry."""
    parts = [("base_model", "Base model", model.get("base_model") or {})]
    if "teacher" in model:
        parts.append(("teacher", "Teacher", model["teacher"] or {}))
    parts += [(f"datasets[{i}]", "Training data", dataset) for i, dataset in enumerate(model.get("datasets") or [])]
    return parts


def license_problems(models: dict[str, dict[str, Any]], links: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for name in [*CUSTOM_MODELS, *HUGGING_FACE_MODELS]:
        model = models.get(name)
        if model is None:
            problems.append(f"{name} is not listed")
            continue
        found = entry_problems(model, ["source", "license"])
        licenses = [model.get("license")]
        if name in HUGGING_FACE_MODELS:
            if not re.fullmatch(r"[0-9a-f]{40}", str(model.get("revision"))):
                found.append("revision is not a full commit hash")
            found += license_file_problems(model)
        else:
            found += entry_problems(model, ["base_model", "datasets"])
            for key, _, part in made_from(model):
                found += entry_problems(part, ["name", "license"], f"{key}.")
                if "license_file" in part:
                    found += license_file_problems(part, f"{key}.")
                licenses.append(part.get("license"))
        for license_name in re.findall(r"\bCC(?: BY[A-Z-]*|0)(?: \d\.\d)?", "; ".join(map(str, licenses))):
            if not links.get(license_name):
                found.append(f"{license_name} has no address in license_links")
        problems += [f"{name}: {problem}" for problem in dict.fromkeys(found)]
    return problems


def models_md(models: dict[str, dict[str, Any]], links: dict[str, str], version: str) -> str:
    def license_of(entry: dict[str, Any]) -> str:
        text = f", text in `LICENSES/{entry['license_file']}`" if "license_file" in entry else ""
        return entry["license"] + text

    lines = [
        f"# Lang3s models {version}",
        "",
        "The models in this image are not covered by the AGPL license of the Lang3s code. Each has its own license,",
        "listed below. `SHA256SUMS` lists the checksum of every file.",
        "",
        "The models are provided as they are, without warranties of any kind, as far as the law allows.",
    ]
    for name in [*CUSTOM_MODELS, *HUGGING_FACE_MODELS]:
        model = models[name]
        lines += ["", f"## {name}", "", f"- Source: {model['source']}"]
        if "revision" in model:
            lines.append(f"- Revision: {model['revision']}")
        lines.append(f"- License: {license_of(model)}")
        lines += [f"- {note}" for note in model.get("notes", [])]
        if name in CUSTOM_MODELS:
            lines += ["", "| Made from | Name | License |", "| --- | --- | --- |"]
            lines += [f"| {role} | {part['name']} | {license_of(part)} |" for _, role, part in made_from(model)]
    lines += ["", "## License links", "", *(f"- {name}: {link}" for name, link in links.items())]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the models image from the files in a filestore.")
    parser.add_argument("filestore", type=Path, help="folder that holds models/embedding and models/adapters")
    parser.add_argument("version", type=image_tag, help="version of the models, also used as the image tag")
    parser.add_argument("--push", metavar="IMAGE", help="publish as IMAGE:VERSION for amd64 and arm64")
    parser.add_argument("--licenses", type=Path, default=HERE / "licenses.json", help="default: %(default)s")
    args = parser.parse_args()

    listed = json.loads(args.licenses.read_text(encoding="utf-8"))
    models = {model["name"]: model for model in listed["models"]}
    links = listed.get("license_links", {})
    problems = [f"{args.licenses.name}: {problem}" for problem in license_problems(models, links)]
    problems += [
        f"{args.filestore}: {name} is missing" for name in REQUIRED_FILES if not (args.filestore / name).is_file()
    ]
    if problems:
        print(*problems, sep="\n", file=sys.stderr)
        return 1

    build_args = {"VERSION": args.version}
    build_args |= {argument: models[name]["revision"] for name, argument in HUGGING_FACE_MODELS.items()}
    if args.push:
        output = ["--platform", "linux/amd64,linux/arm64", "--push"]
    else:
        output = ["--load"]
    with tempfile.TemporaryDirectory() as notices:
        (Path(notices) / "MODELS.md").write_text(models_md(models, links, args.version), encoding="utf-8")
        command = ["docker", "buildx", "build", "--file", str(HERE / "Dockerfile")]
        command += ["--tag", f"{args.push or 'lang3s-models'}:{args.version}"]
        command += ["--build-context", f"filestore={args.filestore.resolve()}"]
        command += ["--build-context", f"notices={notices}"]
        for name, value in build_args.items():
            command += ["--build-arg", f"{name}={value}"]
        return subprocess.run([*command, *output, str(ROOT)], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
