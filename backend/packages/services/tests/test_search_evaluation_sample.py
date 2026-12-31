"""Story 205-search-relevance-check: building a sample of MIRACL (criterion 1).

``download`` and ``list_files`` are replaced on the module, so nothing is read from Hugging Face.
"""

import gzip
import json
import random
import re
from pathlib import Path
from typing import Any

import pytest

from lang3s.services.evaluation import sample
from lang3s.services.evaluation.sample import EvaluationError, build_sample, load_sample

LANGUAGES = {"en": "English", "es": "Spanish", "ja": "Japanese"}
REVISIONS = {
    "miracl/miracl": "5be20db9509754dadad47689368639fcec739c00",
    "miracl/miracl-corpus": "d921ec7e349ce0d28daf30b2da9da5ee698bef0d",
}
JUDGED = {"1#0", "1#1", "2#0", "3#0"}
"""The passages judged for a question of the sample."""

JUDGED_FOR_DROPPED = "4#0"
"""Judged only for q3, which has no relevant passage and so is not in the sample."""

UNJUDGED = {f"{n}#0" for n in range(100, 140)}

type Row = dict[str, str]


class FakeHub:
    """Both datasets on Hugging Face. Every language has the same questions, judgements and passage ids."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.requested: set[tuple[str, str]] = set()
        self.failing: str | None = None
        self.topics = ["q2\tWho is second?", "q10\tWho is tenth?", "q1\tWho is first?", "q3\tIs there no answer?"]
        self.judgements = ["q2\tQ0\t2#0\t1", "q1 Q0 1#0 1", "q1 Q0 3#0 0", "q1\tQ0\t1#1\t1", "q3 Q0 3#0 0"]
        self.judgements += [f"q3 Q0 {JUDGED_FOR_DROPPED} 0"]
        self.corpus = {language: self._passages(language) for language in LANGUAGES}
        self.shards = 3

    @staticmethod
    def _passages(language: str) -> list[Row]:
        # A line separator inside a text must not be taken for the end of a JSON line.
        return [
            {"docid": id_, "title": f"Title {id_}", "text": f"{language} é 川 {id_}\nnext\u2028line"}
            for id_ in sorted({*JUDGED, JUDGED_FOR_DROPPED, *UNJUDGED})
        ]

    def list_files(self, repo: str, revision: str) -> list[str]:
        self.requested.add((repo, revision))
        if repo == "miracl/miracl":
            return [name for language in (*LANGUAGES, "de") for name in self._question_files(language)]
        shards = [f"miracl-corpus-v1.0-{x}/docs-{n}.jsonl.gz" for x in (*LANGUAGES, "de") for n in range(self.shards)]
        return ["README.md", *shards]

    @staticmethod
    def _question_files(language: str) -> list[str]:
        folder = f"miracl-v1.0-{language}"
        return [f"{folder}/{kind}/{kind}.{folder}-dev.tsv" for kind in ("topics", "qrels")]

    def download(self, repo: str, filename: str, revision: str) -> Path:
        self.requested.add((repo, revision))
        if filename == self.failing:
            raise ConnectionError("connection reset")
        path = self.folder / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if shard := re.fullmatch(r"miracl-corpus-v1\.0-(en|es|ja)/docs-(\d+)\.jsonl\.gz", filename):
            rows = self.corpus[shard[1]][int(shard[2]) :: self.shards]
            lines = [json.dumps(row, ensure_ascii=False) for row in rows]
            path.write_bytes(gzip.compress("".join(f"{line}\n" for line in lines).encode()))
        elif any(filename in self._question_files(language) for language in LANGUAGES):
            lines = self.topics if "/topics/" in filename else self.judgements
            path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        else:
            raise AssertionError(f"{filename} is not needed")
        return path


@pytest.fixture
def hub(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    fake = FakeHub(tmp_path_factory.mktemp("hub"))
    monkeypatch.setattr(sample, "download", fake.download)
    monkeypatch.setattr(sample, "list_files", fake.list_files)
    return fake


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_sample_has_the_answerable_questions_all_judged_and_the_asked_number_of_other_passages(
    hub: FakeHub, tmp_path: Path
):
    build_sample(tmp_path / "sample", other_passages=5, seed=7)

    for language in LANGUAGES:
        questions = read(tmp_path / "sample" / f"{language}.questions.jsonl")
        # q3 has no relevant passage and q10 no judgement at all.
        assert [(q["id"], q["text"], sorted(q["relevant"]), q["irrelevant"]) for q in questions] == [
            ("q1", "Who is first?", ["1#0", "1#1"], ["3#0"]),
            ("q2", "Who is second?", ["2#0"], []),
        ]

        passages = read(tmp_path / "sample" / f"{language}.passages.jsonl")
        ids = [passage["id"] for passage in passages]
        assert ids == sorted(set(ids))
        assert set(ids) >= JUDGED
        assert len(ids) == len(JUDGED) + 5
        corpus = {row["docid"]: row for row in hub.corpus[language]}
        for passage in passages:
            row = corpus[passage["id"]]
            assert passage == {"id": row["docid"], "title": row["title"], "text": row["text"]}


def test_passage_judged_only_for_a_dropped_question_is_never_an_other_passage(hub: FakeHub, tmp_path: Path):
    build_sample(tmp_path / "sample", other_passages=len(UNJUDGED), seed=7)

    for language in LANGUAGES:
        assert {passage.id for passage in load_sample(tmp_path / "sample", language).passages} == JUDGED | UNJUDGED


def test_load_sample_reads_back_what_was_built(hub: FakeHub, tmp_path: Path):
    build_sample(tmp_path / "sample", other_passages=5, seed=7)

    loaded = load_sample(tmp_path / "sample", "ja")

    assert [(q.id, q.text, set(q.relevant), set(q.irrelevant)) for q in loaded.questions] == [
        ("q1", "Who is first?", {"1#0", "1#1"}, {"3#0"}),
        ("q2", "Who is second?", {"2#0"}, set()),
    ]
    assert [{"id": p.id, "title": p.title, "text": p.text} for p in loaded.passages] == read(
        tmp_path / "sample" / "ja.passages.jsonl"
    )


def test_seed_alone_decides_the_sample(hub: FakeHub, tmp_path: Path):
    build_sample(tmp_path / "first", other_passages=10, seed=1)
    build_sample(tmp_path / "other", other_passages=10, seed=2)
    # The same data, in other files and in another order.
    hub.shards = 4
    for rows in (hub.topics, hub.judgements, *hub.corpus.values()):
        random.Random(0).shuffle(rows)
    build_sample(tmp_path / "again", other_passages=10, seed=1)

    assert contents(tmp_path / "again") == contents(tmp_path / "first")
    for language in LANGUAGES:
        first, other = (
            {passage.id for passage in load_sample(tmp_path / name, language).passages} for name in ("first", "other")
        )
        assert first != other
        assert first & other >= JUDGED


def test_only_the_pinned_revisions_are_read_and_the_manifest_records_them(hub: FakeHub, tmp_path: Path):
    build_sample(tmp_path / "sample", other_passages=5, seed=7)

    assert hub.requested == set(REVISIONS.items())
    text = (tmp_path / "sample" / "manifest.json").read_text(encoding="utf-8")
    assert json.loads(text)["seed"] == 7
    for expected in (*REVISIONS.values(), "Apache"):
        assert expected in text


@pytest.mark.parametrize("problem", ["missing passage", "download", "too few passages"])
def test_problem_with_a_language_is_named_and_leaves_no_files(hub: FakeHub, tmp_path: Path, problem: str):
    # The last language, so the others are complete by then.
    if problem == "download":
        hub.failing = "miracl-corpus-v1.0-ja/docs-1.jsonl.gz"
    else:
        lacking = "2#0" if problem == "missing passage" else min(UNJUDGED)
        hub.corpus["ja"] = [row for row in hub.corpus["ja"] if row["docid"] != lacking]

    with pytest.raises(EvaluationError, match=r"\bja\b|Japanese"):
        build_sample(tmp_path / "sample", other_passages=len(UNJUDGED), seed=7)

    assert list(tmp_path.iterdir()) == []


def test_existing_directory_is_left_alone(hub: FakeHub, tmp_path: Path):
    (tmp_path / "sample").mkdir()
    (tmp_path / "sample" / "en.passages.jsonl").write_text("earlier sample", encoding="utf-8")

    with pytest.raises(EvaluationError, match=re.escape(str(tmp_path / "sample"))):
        build_sample(tmp_path / "sample", other_passages=5, seed=7)

    assert contents(tmp_path / "sample") == {"en.passages.jsonl": b"earlier sample"}
    assert [path.name for path in tmp_path.iterdir()] == ["sample"]
    assert hub.requested == set()
