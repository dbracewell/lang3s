"""A fixed sample of MIRACL: questions, the passages judged for them, and random other passages."""

import gzip
import hashlib
import heapq
import json
import re
from collections.abc import Collection, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from huggingface_hub import HfApi, hf_hub_download

from lang3s.core import get_logger

from .errors import EvaluationError

LANGUAGES = {"en": "English", "es": "Spanish", "ja": "Japanese"}
QUESTIONS_REPO, CORPUS_REPO = "miracl/miracl", "miracl/miracl-corpus"
REVISIONS = {
    QUESTIONS_REPO: "5be20db9509754dadad47689368639fcec739c00",
    CORPUS_REPO: "d921ec7e349ce0d28daf30b2da9da5ee698bef0d",
}

# Reads the id without parsing the whole line, because the English corpus has 33 million of them.
_DOCID = re.compile(rb'\{"docid": ?"([^"\\]+)"')

logger = get_logger(__name__)


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    relevant: tuple[str, ...]
    """The ids of the passages that answer the question."""

    irrelevant: tuple[str, ...]
    """The ids of the passages that were judged not to answer it."""


@dataclass(frozen=True)
class Passage:
    id: str
    title: str
    text: str


@dataclass(frozen=True)
class Sample:
    questions: list[Question]
    passages: list[Passage]


def download(repo: str, filename: str, revision: str) -> Path:
    """Return the local path of a dataset file, which is downloaded unless it is in the Hugging Face cache."""
    return Path(hf_hub_download(repo, filename, revision=revision, repo_type="dataset"))


def list_files(repo: str, revision: str) -> list[str]:
    return HfApi().list_repo_files(repo, revision=revision, repo_type="dataset")


def build_sample(output_dir: Path, other_passages: int, seed: int) -> None:
    """Write a sample of every language to ``output_dir``, which appears only when it is complete.

    Raises:
        EvaluationError: If the directory exists, or the data cannot be downloaded or is incomplete.
    """
    if output_dir.exists():
        raise EvaluationError(f"{output_dir} already exists. Choose a new directory")
    if other_passages < 0:
        raise EvaluationError("The number of other passages must not be negative")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".search-sample-", dir=output_dir.parent) as temporary:
        folder = Path(temporary) / "sample"
        folder.mkdir()
        counts = {}
        for language in LANGUAGES:
            sample = _sample_language(language, other_passages, seed)
            _write_rows(_questions_file(folder, language), sample.questions)
            _write_rows(_passages_file(folder, language), sample.passages)
            counts[language] = {"questions": len(sample.questions), "passages": len(sample.passages)}
        manifest = {
            "revisions": REVISIONS,
            "license": "Apache-2.0",
            "seed": seed,
            "other_passages": other_passages,
            "counts": counts,
        }
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        folder.rename(output_dir)


def load_sample(directory: Path, language: str) -> Sample:
    """Read what ``build_sample`` wrote for ``language``.

    Raises:
        EvaluationError: If a file is missing or damaged.
    """
    try:
        questions = [
            Question(row["id"], row["text"], tuple(row["relevant"]), tuple(row["irrelevant"]))
            for row in _read_rows(_questions_file(directory, language))
        ]
        passages = [Passage(**row) for row in _read_rows(_passages_file(directory, language))]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise EvaluationError(f"{directory} has no complete {LANGUAGES[language]} sample: {error}") from error
    return Sample(questions, passages)


def _questions_file(folder: Path, language: str) -> Path:
    return folder / f"{language}.questions.jsonl"


def _passages_file(folder: Path, language: str) -> Path:
    return folder / f"{language}.passages.jsonl"


def _write_rows(path: Path, rows: Iterable[Question | Passage]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(json.dumps(asdict(row), ensure_ascii=False) + "\n")


def _read_rows(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as file:
        yield from map(json.loads, file)


def _sample_language(language: str, other_passages: int, seed: int) -> Sample:
    questions, judged = _read_questions(language)
    wanted = {id_ for question in questions for id_ in (*question.relevant, *question.irrelevant)}
    found, others = _read_corpus(language, wanted, judged, other_passages, seed)
    if missing := wanted - found.keys():
        raise EvaluationError(
            f"The {LANGUAGES[language]} corpus lacks {len(missing)} judged passages, such as {min(missing)}"
        )
    if len(others) < other_passages:
        raise EvaluationError(
            f"The {LANGUAGES[language]} corpus has only {len(others)} passages without a judgement, "
            f"but {other_passages} were asked for"
        )
    passages = sorted((found | others).values(), key=lambda passage: passage.id)
    return Sample(questions, passages)


def _read_questions(language: str) -> tuple[list[Question], set[str]]:
    """Return the questions that have a relevant passage, and the ids of all judged passages."""
    folder = f"miracl-v1.0-{language}"
    topics, judgements = (
        _download(language, QUESTIONS_REPO, f"{folder}/{kind}/{kind}.{folder}-dev.tsv").read_text(encoding="utf-8")
        for kind in ("topics", "qrels")
    )
    judged: set[str] = set()
    by_question: dict[str, dict[str, list[str]]] = {}
    for line in filter(None, judgements.split("\n")):
        question_id, _, passage_id, grade = line.split()
        judged.add(passage_id)
        by_question.setdefault(question_id, {"0": [], "1": []})[grade].append(passage_id)

    questions = []
    for line in filter(None, topics.split("\n")):
        question_id, text = line.split("\t", 1)
        grades = by_question.get(question_id)
        if grades and grades["1"]:
            relevant, irrelevant = tuple(sorted(grades["1"])), tuple(sorted(grades["0"]))
            questions.append(Question(question_id, text.strip(), relevant, irrelevant))
    return sorted(questions, key=lambda question: question.id), judged


def _read_corpus(
    language: str, wanted: Collection[str], judged: Collection[str], other_passages: int, seed: int
) -> tuple[dict[str, Passage], dict[str, Passage]]:
    """Return the ``wanted`` passages, and the ones not ``judged`` whose hashes with the seed are the smallest."""
    shard = re.compile(rf"miracl-corpus-v1\.0-{language}/docs-\d+\.jsonl\.gz")
    try:
        names = [name for name in list_files(CORPUS_REPO, REVISIONS[CORPUS_REPO]) if shard.fullmatch(name)]
    except Exception as error:
        raise EvaluationError(f"Could not list the files of the {LANGUAGES[language]} corpus: {error}") from error

    found: dict[str, Passage] = {}
    # The hashes are negative, so that the largest one kept is at the top. Lines are parsed only at the end.
    others: list[tuple[int, bytes]] = []
    prefix = f"{seed} ".encode()
    for number, name in enumerate(names, start=1):
        with gzip.open(_download(language, CORPUS_REPO, name)) as lines:
            for line in lines:
                match = _DOCID.match(line)
                encoded_id = match[1] if match else json.loads(line)["docid"].encode()
                id_ = encoded_id.decode()
                if id_ in judged:
                    if id_ in wanted:
                        found[id_] = _passage(line)
                    continue
                key = -int.from_bytes(hashlib.sha256(prefix + encoded_id).digest())
                if len(others) < other_passages:
                    heapq.heappush(others, (key, line))
                elif others and key > others[0][0]:
                    heapq.heapreplace(others, (key, line))
        logger.info("%s corpus: read file %d of %d", LANGUAGES[language], number, len(names))
    return found, {passage.id: passage for passage in (_passage(line) for _, line in others)}


def _passage(line: bytes) -> Passage:
    row = json.loads(line)
    return Passage(row["docid"], row["title"], row["text"])


def _download(language: str, repo: str, filename: str) -> Path:
    try:
        return download(repo, filename, REVISIONS[repo])
    except Exception as error:
        raise EvaluationError(
            f"Could not download {filename} of the {LANGUAGES[language]} data: {error or type(error).__name__}"
        ) from error
