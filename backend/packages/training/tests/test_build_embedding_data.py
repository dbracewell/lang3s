"""Story 197: ``embedding-build-data`` builds the embedding model's training data from openly licensed sources.

Everything runs offline through the ``lang3s.training`` CLI. ``load_rows`` (the only function that reads datasets) and
``load_teacher`` are replaced on the module, so no dataset or model is loaded. ``load_teacher`` has its own test with a
tiny fake model.
"""

import hashlib
import importlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import torch
import transformers
from click.testing import CliRunner, Result

from lang3s.training.__main__ import cli

type Row = Mapping[str, Any]
type SourceKey = tuple[str, str | None]

WIKIPEDIA = "wikimedia/wikipedia"
WIKI_EN: SourceKey = (WIKIPEDIA, "20231101.en")
WIKI_ES: SourceKey = (WIKIPEDIA, "20231101.es")
WIKI_JA: SourceKey = (WIKIPEDIA, "20231101.ja")
NEWS_EN: SourceKey = ("izumi-lab/wikinews-en-20230728", None)
NEWS_ES: SourceKey = ("Fumika/Wikinews-multilingual", None)
NEWS_JA: SourceKey = ("izumi-lab/wikinews-ja-20230728", None)
TATOEBA_ES: SourceKey = ("sentence-transformers/parallel-sentences-tatoeba", "en-es")
TATOEBA_JA: SourceKey = ("sentence-transformers/parallel-sentences-tatoeba", "en-ja")
ALL_NLI: SourceKey = ("sentence-transformers/all-nli", "triplet")

SOURCES: dict[tuple[str, str], SourceKey] = {
    ("en", "wikipedia"): WIKI_EN,
    ("en", "wikinews"): NEWS_EN,
    ("en", "all-nli"): ALL_NLI,
    ("es", "wikipedia"): WIKI_ES,
    ("es", "wikinews"): NEWS_ES,
    ("es", "tatoeba"): TATOEBA_ES,
    ("ja", "wikipedia"): WIKI_JA,
    ("ja", "wikinews"): NEWS_JA,
    ("ja", "tatoeba"): TATOEBA_JA,
}


def article(text: str) -> Row:
    return {"id": "1", "url": "https://example.org", "title": "Title", "text": text}


def multilingual(lang: str, *paragraphs: str) -> Row:
    return {"title": "Title", "lang": lang, "text": list(paragraphs)}


def plentiful_rows() -> dict[SourceKey, list[Row]]:
    """Every source alone holds 120 distinct usable sentences, more than the 100 per language the tests ask for."""
    n = range(120)
    return {
        WIKI_EN: [article(f"Village {i} lies by the sea. It has {i} small houses.") for i in n],
        WIKI_ES: [article(f"El pueblo {i} está junto al mar. Tiene {i} casas pequeñas.") for i in n],
        WIKI_JA: [article(f"第{i}村は海の近くにある。家が{i}軒建っている。") for i in n],
        NEWS_EN: [article(f"Reporters counted {i} boats on Monday.") for i in n],
        NEWS_ES: [
            row
            for i in n
            for row in (
                multilingual("es", f"La prensa contó {i} barcos el lunes."),
                multilingual("de", f"Die Presse zählte am Montag {i} Boote."),
            )
        ],
        NEWS_JA: [article(f"記者は月曜日に船を{i}隻数えた。") for i in n],
        TATOEBA_ES: [{"english": f"I have {i} books.", "non_english": f"Yo tengo {i} libros."} for i in n],
        TATOEBA_JA: [{"english": f"I have {i} books.", "non_english": f"私は本を{i}冊持っています。"} for i in n],
        ALL_NLI: [
            {
                "anchor": f"A man walks {i} dogs.",
                "positive": f"Someone is outside with {i} dogs.",
                "negative": f"The {i} dogs are asleep.",
            }
            for i in n
        ],
    }


def teacher_vector(text: str) -> np.ndarray:
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    return np.random.default_rng(seed).random(768, dtype=np.float32)


def teacher_vectors(texts: Sequence[str]) -> np.ndarray:
    return np.stack([teacher_vector(text) for text in texts])


class FakeHub:
    """Stands in for Hugging Face: serves ``rows`` and records what the command asks for."""

    def __init__(self) -> None:
        self.rows: dict[SourceKey, Iterable[Row]] = dict(plentiful_rows())
        self.revisions: dict[SourceKey, str] = {}
        self.embed: Callable[[Sequence[str]], np.ndarray] = teacher_vectors
        self.teacher_loads = 0

    def load_rows(self, dataset: str, config: str | None, revision: str, seed: int) -> Iterable[Row]:
        self.revisions[(dataset, config)] = revision
        return self.rows[(dataset, config)]

    def load_teacher(self, batch_size: int) -> Callable[[Sequence[str]], np.ndarray]:
        self.teacher_loads += 1
        return self.embed


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    build_data = importlib.import_module("lang3s.training.embedding.build_data")
    fake = FakeHub()
    monkeypatch.setattr(build_data, "load_rows", fake.load_rows)
    monkeypatch.setattr(build_data, "load_teacher", fake.load_teacher)
    return fake


def build(output_dir: Path, *options: str, per_language: int = 100) -> Result:
    args = ["embedding-build-data", "--output-dir", str(output_dir), "--texts-per-language", str(per_language)]
    return CliRunner().invoke(cli, [*args, *options])


def read_split(output_dir: Path, split: str) -> list[dict[str, str]]:
    return [json.loads(line) for line in (output_dir / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()]


def assert_failed_cleanly(result: Result, parent: Path) -> None:
    assert result.exit_code == 1
    # CliRunner also reports exit code 1 for an uncaught exception, which would be a traceback for the user.
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert list(parent.iterdir()) == []


def test_builds_balanced_data_with_vectors_and_prints_the_counts(
    hub: FakeHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both splits need several chunks, and the last chunk is not full.
    monkeypatch.setattr("lang3s.training.embedding.build_data.EMBED_CHUNK", 7)
    output_dir = tmp_path / "data"

    result = build(output_dir, "--held-out", "0.1")

    assert result.exit_code == 0, result.output
    splits = {split: read_split(output_dir, split) for split in ("train", "heldout")}
    for split, records in splits.items():
        vectors = np.load(output_dir / f"{split}.npy")
        assert vectors.shape == (len(records), 768)
        assert vectors.dtype == np.float16
        np.testing.assert_allclose(vectors, teacher_vectors([r["text"] for r in records]), atol=1e-3)

    records = splits["train"] + splits["heldout"]
    assert Counter(r["language"] for r in records) == {"en": 100, "es": 100, "ja": 100}
    assert len(splits["heldout"]) == 30

    counts = Counter((r["language"], r["source"]) for r in records)
    assert counts.keys() == SOURCES.keys()
    assert all(count <= 30 for (_, source), count in counts.items() if source != "wikipedia")
    for (language, source), count in counts.items():
        assert re.search(rf"\b{language}\b.*\b{source}\b.*\b{count}\b", result.output), (language, source, count)
    assert {f"{language} total 100" for language in ("en", "es", "ja")} <= set(result.output.splitlines())

    # Only the approved sources are read, so no TED talks or MS MARCO.
    assert hub.revisions.keys() == set(SOURCES.values())


def test_splits_articles_and_keeps_each_usable_sentence_once(hub: FakeHub, tmp_path: Path) -> None:
    too_long = "This sentence keeps going " + "and going " * 6 + "until it is too long."
    shared = "Radio Andorra 1939"  # the same text in two languages
    hub.rows = {
        WIKI_EN: [
            article("The river rises in the hills. Is it long? Yes, it is 3.5 km long!\nIt ends at the harbour"),
            article(f"No. {too_long} The  harbour\tfreezes in winter.\n\n{shared}"),
        ],
        NEWS_EN: [article("The river rises in the hills. The mayor resigned on Friday.")],
        ALL_NLI: [
            {
                "anchor": "A man plays a guitar.",
                "positive": "A man plays music.",
                "negative": "The harbour freezes in winter.",
            },
            {"anchor": "A man plays a guitar.", "positive": "A man plays music.", "negative": "A man is asleep."},
        ],
        WIKI_ES: [
            article(f"El río nace en la sierra. ¿Es muy largo? ¡Sí, mide 3.5 km!\nTermina en el puerto\n{shared}")
        ],
        NEWS_ES: [
            multilingual("es", "El alcalde dimitió el viernes. Nadie lo esperaba.", "El río nace en la sierra."),
            multilingual("pt", "O prefeito renunciou na sexta-feira."),
        ],
        TATOEBA_ES: [{"english": "I like the sea.", "non_english": "Me gusta el mar."}],
        WIKI_JA: [
            article("川は山から流れている。とても長いですか？はい、三百キロあります！\n最後は港に着く"),
            article("「行く。」と言った。"),
        ],
        NEWS_JA: [article("市長は金曜日に辞任した。川は山から流れている。")],
        TATOEBA_JA: [
            {"english": "I like the sea.", "non_english": "私は海が好きです。"},
            {"english": "Yes.", "non_english": "はい。"},
        ],
    }
    output_dir = tmp_path / "data"

    # The target is far above what the sources hold, so every usable sentence must be written.
    result = build(output_dir, "--min-chars", "5", "--max-chars", "60", "--held-out", "0.2", per_language=1000)

    assert result.exit_code == 0, result.output
    held_out = read_split(output_dir, "heldout")
    assert held_out
    records = read_split(output_dir, "train") + held_out
    expected = {
        "en": {
            "The river rises in the hills.",
            "Is it long?",
            "Yes, it is 3.5 km long!",
            "It ends at the harbour",
            "The harbour freezes in winter.",
            "The mayor resigned on Friday.",
            "A man plays a guitar.",
            "A man plays music.",
            "A man is asleep.",
        },
        "es": {
            "El río nace en la sierra.",
            "¿Es muy largo?",
            "¡Sí, mide 3.5 km!",
            "Termina en el puerto",
            "El alcalde dimitió el viernes.",
            "Nadie lo esperaba.",
            "Me gusta el mar.",
        },
        "ja": {
            "川は山から流れている。",
            "とても長いですか？",
            "はい、三百キロあります！",
            "「行く。」と言った。",
            "最後は港に着く",
            "市長は金曜日に辞任した。",
            "私は海が好きです。",
        },
    }
    assert sorted(r["text"] for r in records) == sorted([*expected["en"], *expected["es"], *expected["ja"], shared])
    for language, texts in expected.items():
        assert {r["text"] for r in records if r["language"] == language} - {shared} == texts


def test_long_wikipedia_article_gives_at_most_20_texts(hub: FakeHub, tmp_path: Path) -> None:
    hub.rows[WIKI_EN] = [article(" ".join(f"Village {i} lies by the sea." for i in range(40)))]
    output_dir = tmp_path / "data"

    result = build(output_dir)

    assert result.exit_code == 0, result.output
    records = read_split(output_dir, "train") + read_split(output_dir, "heldout")
    assert Counter((r["language"], r["source"]) for r in records)["en", "wikipedia"] == 20


def failing_stream() -> Iterator[Row]:
    yield article("記者は船を数えた。")
    raise ConnectionError("connection reset")


@pytest.mark.parametrize(
    ("source", "rows", "name", "language"),
    [
        pytest.param(NEWS_JA, failing_stream(), "wikinews", "Japanese", id="download-fails"),
        pytest.param(TATOEBA_ES, [{"english": "No.", "non_english": "No."}], "tatoeba", "Spanish", id="nothing-usable"),
    ],
)
def test_unusable_source_stops_the_build(
    hub: FakeHub, tmp_path: Path, source: SourceKey, rows: Iterable[Row], name: str, language: str
) -> None:
    hub.rows[source] = rows

    result = build(tmp_path / "data")

    assert_failed_cleanly(result, tmp_path)
    error = result.output.strip().splitlines()[-1]
    assert name in error
    assert language in error


def test_language_below_a_quarter_of_the_texts_stops_the_build(hub: FakeHub, tmp_path: Path) -> None:
    for source in (WIKI_ES, NEWS_ES, TATOEBA_ES):
        hub.rows[source] = plentiful_rows()[source][:10]

    result = build(tmp_path / "data")

    assert_failed_cleanly(result, tmp_path)
    assert re.search(r"\bes\b|Spanish", result.output.strip().splitlines()[-1])


def out_of_memory(texts: Sequence[str]) -> np.ndarray:
    raise RuntimeError("out of memory")


def too_large_for_float16(texts: Sequence[str]) -> np.ndarray:
    return np.full((len(texts), 768), 1e6, dtype=np.float32)


@pytest.mark.parametrize("embed", [out_of_memory, too_large_for_float16])
def test_teacher_failure_leaves_no_files(
    hub: FakeHub, tmp_path: Path, embed: Callable[[Sequence[str]], np.ndarray]
) -> None:
    hub.embed = embed

    result = build(tmp_path / "data")

    assert result.exit_code == 1
    assert hub.teacher_loads == 1
    assert list(tmp_path.iterdir()) == []


def test_manifest_records_the_origin_of_every_text(hub: FakeHub, tmp_path: Path) -> None:
    output_dir = tmp_path / "data"

    result = build(output_dir, "--seed", "7")

    assert result.exit_code == 0, result.output
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed"] == 7
    teacher = manifest["teacher"]
    assert teacher["name"] and teacher["license"]
    assert re.fullmatch(r"[0-9a-f]{40}", teacher["revision"])

    records = read_split(output_dir, "train") + read_split(output_dir, "heldout")
    written = Counter((r["language"], r["source"]) for r in records)
    assert len(manifest["sources"]) == len(SOURCES)
    entries = {(entry["language"], entry["name"]): entry for entry in manifest["sources"]}
    assert entries.keys() == SOURCES.keys()
    for key, entry in entries.items():
        assert (entry["dataset"], entry["config"]) == SOURCES[key]
        assert entry["texts"] == written[key]
        assert entry["license"]
        assert re.fullmatch(r"[0-9a-f]{40}", entry["revision"])
        assert entry["revision"] == hub.revisions[SOURCES[key]]


def test_seed_decides_the_texts_and_their_order(hub: FakeHub, tmp_path: Path) -> None:
    for name, seed in (("first", "1"), ("again", "1"), ("other", "2")):
        result = build(tmp_path / name, "--seed", seed)
        assert result.exit_code == 0, result.output

    for file in ("train.jsonl", "heldout.jsonl"):
        first = (tmp_path / "first" / file).read_bytes()
        assert (tmp_path / "again" / file).read_bytes() == first
        assert (tmp_path / "other" / file).read_bytes() != first


def test_existing_output_directory_is_left_alone(hub: FakeHub, tmp_path: Path) -> None:
    output_dir = tmp_path / "data"
    output_dir.mkdir()
    (output_dir / "train.jsonl").write_text("earlier build", encoding="utf-8")

    result = build(output_dir)

    assert result.exit_code != 0
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert [path.name for path in tmp_path.rglob("*")] == ["data", "train.jsonl"]
    assert (output_dir / "train.jsonl").read_text(encoding="utf-8") == "earlier build"
    assert hub.revisions == {}
    assert hub.teacher_loads == 0


PADDING = 999


def fake_tokenizer(texts: Sequence[str], **_: Any) -> transformers.BatchEncoding:
    """One token per character, padded to the longest text."""
    width = max(len(text) for text in texts)
    ids = [[ord(char) for char in text] + [PADDING] * (width - len(text)) for text in texts]
    mask = [[1] * len(text) + [0] * (width - len(text)) for text in texts]
    return transformers.BatchEncoding({"input_ids": torch.tensor(ids), "attention_mask": torch.tensor(mask)})


class FakeModel(torch.nn.Module):
    """The hidden state of a token is its id and the square of its id, so padding is not zero."""

    def forward(self, input_ids: torch.Tensor, attention_mask: torch.Tensor) -> SimpleNamespace:
        return SimpleNamespace(last_hidden_state=torch.stack([input_ids, input_ids**2], dim=-1).float())


def test_teacher_averages_the_tokens_of_each_text_in_input_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    monkeypatch.setattr(transformers.AutoTokenizer, "from_pretrained", lambda *_, **__: fake_tokenizer)
    monkeypatch.setattr(transformers.AutoModel, "from_pretrained", lambda *_, **__: FakeModel())
    texts = ["dog", "a", "horses", "an", "mouse"]
    build_data = importlib.import_module("lang3s.training.embedding.build_data")

    vectors = build_data.load_teacher(batch_size=2)(texts)

    expected = [np.mean([[ord(char), ord(char) ** 2] for char in text], axis=0) for text in texts]
    np.testing.assert_allclose(vectors, expected, rtol=1e-5)
