"""Story 117: the build_wiki_bio_corpus command that regenerates the Wikipedia biography corpus.

AC1 (biography paragraphs of at least 20 words, one normalized paragraph per line, stop at ``--max-words``),
AC2 (biography lead detection), AC3 (``PATH.meta.json`` metadata and attribution), AC4 (atomic writes and
``--max-words`` validation before any download), AC5 (``datasets`` declared and imported lazily), AC6 (offline tests
with a fake dataset loader).
"""

import hashlib
import json
import os
import random
import subprocess
import sys
import tomllib
import types
from collections.abc import Iterator, Mapping
from io import StringIO
from pathlib import Path

import pytest

from lang3s.training.coref import build_wiki_bio_corpus
from lang3s.training.coref.build_wiki_bio_corpus import (
    DATASET_NAME,
    DEFAULT_CONFIG,
    MIN_PARAGRAPH_WORDS,
    build_corpus,
    is_biography,
    main,
    paragraphs,
)

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# --- realistic article texts -------------------------------------------------------------------------------------

EINSTEIN = (
    "Albert Einstein (14 March 1879 – 18 April 1955) was a German-born theoretical physicist who is best known for "
    "developing the theory of relativity. Einstein also made important contributions to quantum mechanics.\n"
    "Early life\n"
    "Einstein was born in Ulm, in the Kingdom of Württemberg in the German Empire, on 14 March 1879. His parents "
    "were Hermann Einstein, a salesman and engineer, and Pauline Koch.\n"
)
EINSTEIN_LINES = [
    "Albert Einstein (14 March 1879 – 18 April 1955) was a German-born theoretical physicist who is best known for "
    "developing the theory of relativity. Einstein also made important contributions to quantum mechanics.",
    "Einstein was born in Ulm, in the Kingdom of Württemberg in the German Empire, on 14 March 1879. His parents "
    "were Hermann Einstein, a salesman and engineer, and Pauline Koch.",
]

AGA_KHAN = (
    "Aga Khan I (1804–1881) was the governor of Kirman, the 46th Imam of the Nizari Ismailis, and a prominent "
    "political figure in Persia and later in British India. He was the first Nizari Imam to hold the title Aga Khan."
)

VAN_VOGT = (
    "Alfred Elton van Vogt (April 26, 1912 – January 26, 2000) was a Canadian-born science fiction author. His "
    "fragmented, bizarre narrative style influenced later science fiction writers, notably Philip K. Dick."
)

AGASSI = (
    "Andre Agassi (born April 29, 1970) is an American former professional tennis player. He was ranked world No. 1 "
    "in singles by the Association of Tennis Professionals for a total of 101 weeks during his career."
)

CIVIL_WAR = (
    "American Civil War (1861–1865) was a civil war in the United States between the Union and the Confederacy, "
    "which was formed in 1861 by states that had seceded from the Union. The central conflict concerned slavery."
)

REVOLUTIONARY_WAR = (
    "American Revolutionary War (1775–1783) was an armed conflict that comprised the final eight years of the "
    "broader American Revolution, in which American Patriot forces defeated the British. It secured independence."
)

AMAZING_GRACE = (
    '"Amazing Grace" is a Christian hymn published in 1779 with words written in 1772 by English Anglican clergyman '
    "and poet John Newton (1725–1807). It is an immensely popular hymn, particularly in the United States, where it "
    "is used for both religious and secular purposes."
)

ANGOLA_ECONOMY = (
    "The economy of Angola remains heavily influenced by the effects of four decades of conflict in the second half "
    "of the 20th century, the war for independence against Portugal (1961–75) and the subsequent civil war. Oil "
    "production dominates exports."
)

ALBERT_II = (
    "Albert II may refer to:\n"
    "Albert II, Margrave of Brandenburg (c. 1177–1220)\n"
    "Albert II of Belgium (born 1934), King of the Belgians from 1993 to 2013\n"
    "Albert II, Prince of Monaco (born 1958), reigning Prince of Monaco since 2005\n"
)

BACH_DISAMBIGUATION = (
    "Johann Sebastian Bach (31 March 1685 – 28 July 1750) was a German composer and musician of the late Baroque "
    "period. He is known for his orchestral music such as the Brandenburg Concertos."
)

ALP_ARSLAN = (
    "Alp Arslan, born Muhammad bin Dawud Chaghri, was the second sultan of the Seljuk Empire and great-grandson of "
    "Seljuk, the eponymous founder of the dynasty. He greatly expanded the Seljuk territory and consolidated power."
)


def words(n: int, stem: str = "word") -> str:
    return " ".join(f"{stem}{i}" for i in range(n))


def bio_article(name: str, paragraph_words: int, count: int) -> str:
    """A biography lead followed by ``count - 1`` extra paragraphs, each exactly ``paragraph_words`` words long."""
    lead_prefix = f"{name} (1 January 1900 – 2 February 1980) was a person"
    lead = lead_prefix + " " + words(paragraph_words - len(lead_prefix.split()), "lead")
    rest = [words(paragraph_words, f"p{i}x") for i in range(1, count)]
    return "\n".join([lead, "Career", *rest])


class RecordingRows:
    """A fake dataset stream that counts how many rows the consumer has pulled."""

    def __init__(self, rows: list[Mapping[str, str]]) -> None:
        self.rows = rows
        self.consumed = 0

    def __iter__(self) -> Iterator[Mapping[str, str]]:
        for row in self.rows:
            self.consumed += 1
            yield row


# --- AC2: biography detection ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Albert Einstein", EINSTEIN),
        ("Aga Khan I", AGA_KHAN),
        ("A. E. van Vogt", VAN_VOGT),
        ("Andre Agassi", AGASSI),
    ],
)
def test_biography_leads_are_accepted(title: str, text: str):
    assert is_biography(title, text) is True


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Albert II", ALBERT_II),
        ("Bach (disambiguation)", BACH_DISAMBIGUATION),
        ("American Civil War", CIVIL_WAR),
        ("American Revolutionary War", REVOLUTIONARY_WAR),
        ("Amazing Grace", AMAZING_GRACE),
        ("Economy of Angola", ANGOLA_ECONOMY),
        ("Alp Arslan", ALP_ARSLAN),
    ],
    ids=[
        "may-refer-to",
        "disambiguation-title",
        "event-civil-war",
        "event-revolutionary-war",
        "subject-after-is",
        "subject-after-remains",
        "no-parenthetical",
    ],
)
def test_non_biography_leads_are_rejected(title: str, text: str):
    assert is_biography(title, text) is False


def test_disambiguation_title_rejects_a_lead_that_is_otherwise_a_biography():
    assert is_biography("Johann Sebastian Bach", BACH_DISAMBIGUATION) is True
    assert is_biography("Bach (disambiguation)", BACH_DISAMBIGUATION) is False


def test_empty_text_is_not_a_biography():
    assert is_biography("Nobody", "") is False


# Review triage C1/T3 (abbreviated and nested life markers) and D1 (subjects with initials or suffixes).
BORN_ABBREVIATED = (
    "Jane Doe (b. 1950) is an English novelist and essayist. Her first novel won the Booker Prize, and her later work "
    "explores memory, family, and the post-war English countryside in a series of acclaimed books."
)
DIED_ABBREVIATED = (
    "John of Gaunt (d. 1399) was an English prince, military leader, and statesman. He was the third surviving son "
    "of King Edward III of England and the father of King Henry IV."
)
DIED_SPELLED_OUT = (
    "Henry Smith (died 1920) was an English cricketer who played first-class cricket for Surrey. He was a "
    "right-handed batsman and an occasional bowler who appeared in more than forty matches."
)
NESTED_PARENTHETICAL = (
    "Ahmed II (Ottoman Turkish: أحمد ثانى (Aḥmed-i sānī); 25 February 1643 – 6 February 1695) was the sultan of the "
    "Ottoman Empire from 1691 to 1695. Ahmed II was the son of Sultan Ibrahim and spent most of his life confined."
)
KENNEDY = (
    "John F. Kennedy (May 29, 1917 – November 22, 1963) was an American politician who served as the 35th president "
    "of the United States from 1961 until his assassination in 1963. He was the youngest person elected president."
)
TOLKIEN = (
    "J. R. R. Tolkien (3 January 1892 – 2 September 1973) was an English writer and philologist. He was the author "
    "of the high fantasy works The Hobbit and The Lord of the Rings, and a professor at Oxford."
)
WELLS = (
    "H. G. Wells (21 September 1866 – 13 August 1946) was an English writer, prolific in many genres. He wrote more "
    "than fifty novels and dozens of short stories, and is often called a father of science fiction."
)
KING = (
    "Martin Luther King Jr. (January 15, 1929 – April 4, 1968) was an American Christian minister, activist, and "
    "political philosopher who was one of the most prominent leaders in the civil rights movement."
)
SENTENCE_BREAK_BEFORE_PARENTHETICAL = (
    "The band formed in London. Smith (1950–2001) was its founder and principal songwriter for two decades. The "
    "group released seven studio albums and toured widely across Europe and North America."
)


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("Jane Doe", BORN_ABBREVIATED),
        ("John of Gaunt", DIED_ABBREVIATED),
        ("Henry Smith (cricketer)", DIED_SPELLED_OUT),
        ("Ahmed II", NESTED_PARENTHETICAL),
    ],
    ids=["b-year", "d-year", "died-year", "nested-parenthetical"],
)
def test_abbreviated_and_nested_life_markers_are_accepted(title: str, text: str):
    assert is_biography(title, text) is True


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("John F. Kennedy", KENNEDY),
        ("J. R. R. Tolkien", TOLKIEN),
        ("H. G. Wells", WELLS),
        ("Martin Luther King Jr.", KING),
    ],
    ids=["middle-initial", "three-initials", "two-initials", "suffix-jr"],
)
def test_subjects_with_initials_or_suffixes_are_accepted(title: str, text: str):
    assert is_biography(title, text) is True


def test_a_real_sentence_break_before_the_parenthetical_is_rejected():
    assert is_biography("The Band", SENTENCE_BREAK_BEFORE_PARENTHETICAL) is False


# --- AC1: paragraph filtering ------------------------------------------------------------------------------------


def test_module_constants():
    assert DATASET_NAME == "wikimedia/wikipedia"
    assert DEFAULT_CONFIG == "20231101.en"
    assert MIN_PARAGRAPH_WORDS == 20


def test_paragraphs_drops_short_lines_and_headings():
    assert list(paragraphs(EINSTEIN)) == EINSTEIN_LINES


def test_paragraphs_keeps_exactly_twenty_words_and_drops_nineteen():
    twenty = words(20, "a")
    nineteen = words(19, "b")
    assert list(paragraphs(f"{nineteen}\n{twenty}\n")) == [twenty]


def test_paragraphs_normalizes_all_whitespace_runs():
    raw = "  " + "\t".join(words(10, "x").split()) + "    " + "  ".join(words(10, "y").split()) + "  \r"
    expected = words(10, "x") + " " + words(10, "y")
    assert list(paragraphs(raw)) == [expected]


def test_paragraphs_of_blank_text_yield_nothing():
    assert list(paragraphs("")) == []
    assert list(paragraphs("\n\n   \n")) == []


def test_paragraphs_returns_an_iterator():
    result = paragraphs(EINSTEIN)
    assert iter(result) is result


# --- AC1: build_corpus word limit and stats -----------------------------------------------------------------------


def test_build_corpus_writes_only_biography_paragraphs():
    rows = [
        {"title": "Albert Einstein", "text": EINSTEIN},
        {"title": "American Civil War", "text": CIVIL_WAR},
        {"title": "Albert II", "text": ALBERT_II},
        {"title": "Aga Khan I", "text": AGA_KHAN},
    ]
    out = StringIO()
    stats = build_corpus(rows, out, max_words=1_000_000)

    expected = [*EINSTEIN_LINES, AGA_KHAN]
    assert out.getvalue() == "".join(line + "\n" for line in expected)
    assert stats.articles == 4
    assert stats.biographies == 2
    assert stats.words == sum(len(line.split()) for line in expected)


def test_non_biography_articles_contribute_no_lines():
    rows = [{"title": "American Civil War", "text": CIVIL_WAR}, {"title": "Amazing Grace", "text": AMAZING_GRACE}]
    out = StringIO()
    stats = build_corpus(rows, out, max_words=1_000_000)
    assert out.getvalue() == ""
    assert (stats.articles, stats.biographies, stats.words) == (2, 0, 0)


def test_build_corpus_stops_after_the_article_that_crosses_the_limit():
    rows = RecordingRows(
        [
            {"title": "Person One", "text": bio_article("Person One", 25, 2)},  # 50 words
            {"title": "American Civil War", "text": CIVIL_WAR},
            {"title": "Person Two", "text": bio_article("Person Two", 25, 2)},  # 50 words, crosses 60
            {"title": "Person Three", "text": bio_article("Person Three", 25, 2)},
        ]
    )
    out = StringIO()
    stats = build_corpus(rows, out, max_words=60)

    assert rows.consumed == 3
    assert (stats.articles, stats.biographies, stats.words) == (3, 2, 100)
    lines = out.getvalue().splitlines()
    assert len(lines) == 4
    assert all(len(line.split()) == 25 for line in lines)
    assert not any("Person Three" in line for line in lines)


def test_build_corpus_stops_when_the_limit_is_reached_exactly():
    rows = RecordingRows(
        [
            {"title": "Person One", "text": bio_article("Person One", 25, 2)},
            {"title": "Person Two", "text": bio_article("Person Two", 25, 2)},
        ]
    )
    out = StringIO()
    stats = build_corpus(rows, out, max_words=50)
    assert rows.consumed == 1
    assert (stats.articles, stats.biographies, stats.words) == (1, 1, 50)


def test_build_corpus_reads_every_row_when_the_limit_is_never_reached():
    rows = RecordingRows([{"title": "Person One", "text": bio_article("Person One", 25, 2)}])
    stats = build_corpus(rows, StringIO(), max_words=1_000)
    assert rows.consumed == 1
    assert (stats.articles, stats.biographies, stats.words) == (1, 1, 50)


def test_build_corpus_with_no_rows():
    out = StringIO()
    stats = build_corpus([], out, max_words=10)
    assert out.getvalue() == ""
    assert (stats.articles, stats.biographies, stats.words) == (0, 0, 0)


# --- AC1, AC3: main end to end with a fake loader ------------------------------------------------------------------


@pytest.fixture
def fake_loader(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the dataset loader with an offline one; returns the list of configs it was called with."""
    calls: list[str] = []

    def load(config: str):
        calls.append(config)
        return iter(
            [
                {"title": "Albert Einstein", "text": EINSTEIN},
                {"title": "American Civil War", "text": CIVIL_WAR},
                {"title": "Aga Khan I", "text": AGA_KHAN},
            ]
        )

    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", load)
    return calls


def meta_path(output: Path) -> Path:
    return Path(str(output) + ".meta.json")


def test_main_writes_corpus_and_metadata(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    assert main(["--output", str(output), "--max-words", "1000"]) == 0

    expected = [*EINSTEIN_LINES, AGA_KHAN]
    assert output.read_text(encoding="utf-8").splitlines() == expected
    assert fake_loader == [DEFAULT_CONFIG]

    meta = json.loads(meta_path(output).read_text(encoding="utf-8"))
    assert meta["dataset"] == "wikimedia/wikipedia"
    assert meta["config"] == "20231101.en"
    assert meta["max_words"] == 1000
    assert meta["articles"] == 3
    assert meta["biographies"] == 2
    assert meta["words"] == sum(len(line.split()) for line in expected)
    assert "CC BY-SA 4.0" in meta["license"]
    assert "Wikipedia" in meta["attribution"]


def test_main_stops_at_max_words(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    main(["--output", str(output), "--max-words", "1"])
    assert output.read_text(encoding="utf-8").splitlines() == EINSTEIN_LINES
    meta = json.loads(meta_path(output).read_text(encoding="utf-8"))
    assert meta["articles"] == 1
    assert meta["biographies"] == 1
    assert meta["max_words"] == 1


def test_main_forwards_config(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    main(["--output", str(output), "--config", "20231101.fr", "--max-words", "1000"])
    assert fake_loader == ["20231101.fr"]
    assert json.loads(meta_path(output).read_text(encoding="utf-8"))["config"] == "20231101.fr"


def test_main_default_max_words(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    main(["--output", str(output)])
    assert json.loads(meta_path(output).read_text(encoding="utf-8"))["max_words"] == 50_000_000


def test_main_requires_output(fake_loader: list[str]):
    with pytest.raises(SystemExit) as exc:
        main(["--max-words", "10"])
    assert exc.value.code != 0
    assert fake_loader == []


# --- AC4: argument validation and atomic writes -------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "-5"])
def test_max_words_below_one_is_an_argparse_error_before_download(tmp_path: Path, fake_loader: list[str], value: str):
    output = tmp_path / "bios.txt"
    with pytest.raises(SystemExit) as exc:
        main(["--output", str(output), "--max-words", value])
    assert exc.value.code not in (0, None)
    assert fake_loader == []
    assert list(tmp_path.iterdir()) == []


def test_output_is_written_to_a_temp_file_in_the_same_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    output = tmp_path / "bios.txt"
    seen: dict[str, object] = {}

    def load(_config: str):
        yield {"title": "Albert Einstein", "text": EINSTEIN}
        seen["output_exists"] = output.exists()
        seen["other_files"] = sorted(p.name for p in tmp_path.iterdir() if p != output)
        yield {"title": "Aga Khan I", "text": AGA_KHAN}

    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", load)
    main(["--output", str(output), "--max-words", "1000"])

    assert seen["output_exists"] is False
    assert seen["other_files"], "expected a temporary file next to the output while streaming"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bios.txt", "bios.txt.meta.json"]


def failing_loader(_config: str):
    yield {"title": "Albert Einstein", "text": EINSTEIN}
    raise RuntimeError("stream interrupted")


def test_failure_mid_stream_leaves_no_output_and_no_temp_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", failing_loader)
    output = tmp_path / "bios.txt"
    with pytest.raises(RuntimeError, match="stream interrupted"):
        main(["--output", str(output), "--max-words", "1000"])
    assert not output.exists()
    assert not meta_path(output).exists()
    assert list(tmp_path.iterdir()) == []


def test_failure_mid_stream_leaves_existing_output_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", failing_loader)
    output = tmp_path / "bios.txt"
    output.write_text("previous corpus\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        main(["--output", str(output), "--max-words", "1000"])
    assert output.read_text(encoding="utf-8") == "previous corpus\n"
    assert [p.name for p in tmp_path.iterdir()] == ["bios.txt"]


def test_loader_failure_before_streaming_leaves_no_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def broken(_config: str):
        raise RuntimeError("cannot load")

    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", broken)
    with pytest.raises(RuntimeError, match="cannot load"):
        main(["--output", str(tmp_path / "bios.txt"), "--max-words", "1000"])
    assert list(tmp_path.iterdir()) == []


# Review triage C2/T4: a failing final rename still cleans up the temporary file.


@pytest.fixture
def failing_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args, **_kwargs):
        raise OSError("rename failed")

    monkeypatch.setattr(build_wiki_bio_corpus.os, "replace", boom)
    monkeypatch.setattr(build_wiki_bio_corpus.os, "rename", boom)


def test_failed_rename_leaves_no_temp_files_or_output(tmp_path: Path, fake_loader: list[str], failing_rename: None):
    output = tmp_path / "bios.txt"
    with pytest.raises(OSError, match="rename failed"):
        main(["--output", str(output), "--max-words", "1000"])
    assert list(tmp_path.iterdir()) == []


def test_failed_rename_leaves_existing_output_untouched(tmp_path: Path, fake_loader: list[str], failing_rename: None):
    output = tmp_path / "bios.txt"
    output.write_text("previous corpus\n", encoding="utf-8")
    with pytest.raises(OSError, match="rename failed"):
        main(["--output", str(output), "--max-words", "1000"])
    assert output.read_text(encoding="utf-8") == "previous corpus\n"
    assert not meta_path(output).exists()
    assert [p.name for p in tmp_path.iterdir()] == ["bios.txt"]


def test_main_creates_missing_parent_directories(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "nested" / "deeper" / "bios.txt"
    assert main(["--output", str(output), "--max-words", "1000"]) == 0
    assert output.read_text(encoding="utf-8").splitlines() == [*EINSTEIN_LINES, AGA_KHAN]
    assert meta_path(output).exists()


# Review triage D2: an output path that is a directory is rejected before any download.


def test_output_that_is_a_directory_is_an_argparse_error_before_download(tmp_path: Path, fake_loader: list[str]):
    target = tmp_path / "corpus"
    target.mkdir()
    (target / "keep.txt").write_text("keep\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["--output", str(target), "--max-words", "1000"])
    assert exc.value.code not in (0, None)
    assert fake_loader == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["corpus"]
    assert [p.name for p in target.iterdir()] == ["keep.txt"]


# Review triage T1: an interrupted run (Ctrl-C) leaves no partial corpus.


def interrupted_loader(_config: str):
    yield {"title": "Albert Einstein", "text": EINSTEIN}
    raise KeyboardInterrupt


def test_keyboard_interrupt_leaves_no_output_and_no_temp_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", interrupted_loader)
    output = tmp_path / "bios.txt"
    with pytest.raises(KeyboardInterrupt):
        main(["--output", str(output), "--max-words", "1000"])
    assert list(tmp_path.iterdir()) == []


def test_keyboard_interrupt_leaves_existing_output_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", interrupted_loader)
    output = tmp_path / "bios.txt"
    output.write_text("previous corpus\n", encoding="utf-8")
    with pytest.raises(KeyboardInterrupt):
        main(["--output", str(output), "--max-words", "1000"])
    assert output.read_text(encoding="utf-8") == "previous corpus\n"
    assert [p.name for p in tmp_path.iterdir()] == ["bios.txt"]


# Review triage T2: the real loader streams the train split through datasets.load_dataset.


def test_load_dataset_rows_streams_the_train_split(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[tuple, dict]] = []
    sentinel = object()

    def load_dataset(*args, **kwargs):
        calls.append((args, kwargs))
        return sentinel

    fake = types.ModuleType("datasets")
    fake.load_dataset = load_dataset  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "datasets", fake)

    assert build_wiki_bio_corpus.load_dataset_rows("20231101.fr") is sentinel
    assert calls == [(("wikimedia/wikipedia", "20231101.fr"), {"split": "train", "streaming": True})]


# Review triage D5: the attribution links the CC BY-SA 4.0 license.


def test_meta_attribution_links_the_license(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    main(["--output", str(output), "--max-words", "1000"])
    meta = json.loads(meta_path(output).read_text(encoding="utf-8"))
    assert "https://creativecommons.org/licenses/by-sa/4.0/" in meta["attribution"]


# --- AC5: lazy datasets import and declared dependency --------------------------------------------------------------


def test_importing_the_module_does_not_import_datasets(tmp_path: Path):
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    env["HF_DATASETS_OFFLINE"] = "1"
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_HOME"] = str(tmp_path / "hf-home-does-not-exist")
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, lang3s.training.coref.build_wiki_bio_corpus; print('datasets' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    assert proc.stdout.strip().splitlines()[-1] == "False"


def test_datasets_is_declared_in_training_dependencies():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    names = [
        dep.split(";")[0].strip().split("[")[0].split(">")[0].split("<")[0].split("=")[0].split("~")[0].strip()
        for dep in project["dependencies"]
    ]
    assert "datasets" in names


# =================================================================================================================
# Story 120: seeded, order-independent sampling across the whole dump.
#
# AC1 (``--sample-rate``/``--seed`` and SHA-256 title selection), AC2 (default rate 1.0 is byte-identical), AC3
# (same seed and rate -> same output; different seeds -> different subsets), AC4 (sampling before biography
# detection; ``articles``, ``sampled``, ``sample_rate``, ``seed`` metadata), AC5 (argparse validation before any
# download), AC6 (offline tests with a fake dataset loader).
#
# ``is_sampled`` is looked up on the module inside each test so that a missing function fails only these tests.
# =================================================================================================================


def reference_value(title: str, seed: int) -> float:
    """The approved selection formula: the first 8 bytes of SHA-256("{seed}:{title}") as a fraction of 2**64."""
    digest = hashlib.sha256(f"{seed}:{title}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def reference_sampled(title: str, seed: int, rate: float) -> bool:
    return rate >= 1.0 or reference_value(title, seed) < rate


def synthetic_titles(n: int) -> list[str]:
    return [f"Synthetic Person {i}" for i in range(n)]


def selected(titles: list[str], seed: int, rate: float) -> set[str]:
    return {t for t in titles if build_wiki_bio_corpus.is_sampled(t, seed, rate)}


def bio_rows(n: int, paragraph_words: int = 25, count: int = 2) -> list[dict[str, str]]:
    return [{"title": f"Person {i}", "text": bio_article(f"Person {i}", paragraph_words, count)} for i in range(n)]


# --- AC1: is_sampled formula (golden values) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "seed", "rate", "expected"),
    [
        ("Albert Einstein", 0, 0.5, True),  # value ~0.0904
        ("Aga Khan I", 7, 0.25, False),  # value ~0.6491
        ("Aga Khan I", 1, 0.05, True),  # value ~0.0110
        ("Albert Einstein", 4, 0.8, False),  # value ~0.8268
        ("Aga Khan I", 0, 0.5, False),  # value ~0.7155
        ("Albert Einstein", 2, 0.5, False),  # value ~0.5533
    ],
)
def test_is_sampled_golden_values(title: str, seed: int, rate: float, expected: bool):
    assert build_wiki_bio_corpus.is_sampled(title, seed, rate) is expected


def test_is_sampled_matches_the_sha256_formula_just_below_and_above_the_rate():
    titles = synthetic_titles(300)
    for seed in (0, 3, 42):
        for title in titles:
            value = reference_value(title, seed)
            # Rates straddling the value as tightly as floats allow pin both the "< rate" comparison and the formula.
            assert build_wiki_bio_corpus.is_sampled(title, seed, value) is False
            above = value + 1e-12
            if above < 1.0:
                assert build_wiki_bio_corpus.is_sampled(title, seed, above) is True
            assert build_wiki_bio_corpus.is_sampled(title, seed, 0.5) is reference_sampled(title, seed, 0.5)


def test_is_sampled_hashes_seed_colon_title_in_utf8():
    title = "Gödel, Kurt — 日本"
    for seed in range(20):
        assert build_wiki_bio_corpus.is_sampled(title, seed, 0.5) is reference_sampled(title, seed, 0.5)


def test_is_sampled_returns_a_bool():
    assert type(build_wiki_bio_corpus.is_sampled("Albert Einstein", 0, 0.5)) is bool
    assert type(build_wiki_bio_corpus.is_sampled("Albert Einstein", 0, 1.0)) is bool


# --- AC1/AC3: determinism and order independence ----------------------------------------------------------------


def test_is_sampled_is_deterministic():
    for title in synthetic_titles(50):
        first = build_wiki_bio_corpus.is_sampled(title, 11, 0.3)
        assert all(build_wiki_bio_corpus.is_sampled(title, 11, 0.3) is first for _ in range(3))


def test_selection_is_independent_of_stream_order():
    titles = synthetic_titles(500)
    shuffled = titles[:]
    random.Random(1234).shuffle(shuffled)
    assert selected(titles, 5, 0.3) == selected(shuffled, 5, 0.3)


def test_different_seeds_select_different_subsets():
    titles = synthetic_titles(200)
    by_seed = [selected(titles, seed, 0.5) for seed in range(4)]
    for i in range(len(by_seed)):
        for j in range(i + 1, len(by_seed)):
            assert by_seed[i] != by_seed[j]


# --- AC1: rate behavior --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("rate", [0.1, 0.5, 0.9])
def test_fraction_selected_tracks_the_rate(rate: float):
    titles = synthetic_titles(2000)
    fraction = len(selected(titles, 0, rate)) / len(titles)
    assert abs(fraction - rate) <= 0.05


def test_rate_one_selects_every_title():
    titles = synthetic_titles(500)
    for seed in (0, 1, 99):
        assert selected(titles, seed, 1.0) == set(titles)


def test_tiny_rate_selects_nothing():
    assert selected(synthetic_titles(200), 0, 1e-9) == set()


def test_lower_rate_selects_a_subset_of_a_higher_rate_with_the_same_seed():
    titles = synthetic_titles(500)
    assert selected(titles, 8, 0.2) <= selected(titles, 8, 0.6)


# --- AC2: default rate 1.0 keeps the current output --------------------------------------------------------------


def test_build_corpus_defaults_keep_every_row_and_count_sampled():
    rows = [
        {"title": "Albert Einstein", "text": EINSTEIN},
        {"title": "American Civil War", "text": CIVIL_WAR},
        {"title": "Albert II", "text": ALBERT_II},
        {"title": "Aga Khan I", "text": AGA_KHAN},
    ]
    out = StringIO()
    stats = build_corpus(rows, out, max_words=1_000_000)
    assert out.getvalue() == "".join(line + "\n" for line in [*EINSTEIN_LINES, AGA_KHAN])
    assert stats.sampled == stats.articles == 4


def test_build_corpus_explicit_rate_one_matches_defaults_for_any_seed():
    rows = bio_rows(30)
    baseline = StringIO()
    build_corpus(rows, baseline, max_words=1_000_000)
    for seed in (0, 17):
        out = StringIO()
        stats = build_corpus(rows, out, max_words=1_000_000, sample_rate=1.0, seed=seed)
        assert out.getvalue() == baseline.getvalue()
        assert stats.sampled == stats.articles == 30


def test_main_default_output_is_byte_identical_to_explicit_rate_one(tmp_path: Path, fake_loader: list[str]):
    default_out = tmp_path / "default.txt"
    explicit_out = tmp_path / "explicit.txt"
    assert main(["--output", str(default_out), "--max-words", "1000"]) == 0
    assert main(["--output", str(explicit_out), "--max-words", "1000", "--sample-rate", "1.0", "--seed", "0"]) == 0

    expected = "".join(line + "\n" for line in [*EINSTEIN_LINES, AGA_KHAN])
    assert default_out.read_bytes() == expected.encode("utf-8")
    assert explicit_out.read_bytes() == default_out.read_bytes()

    meta = json.loads(meta_path(default_out).read_text(encoding="utf-8"))
    assert meta["sample_rate"] == 1.0
    assert meta["seed"] == 0
    assert meta["sampled"] == meta["articles"] == 3


def test_parse_args_sampling_defaults(tmp_path: Path):
    args = build_wiki_bio_corpus.parse_args(["--output", str(tmp_path / "bios.txt")])
    assert args.sample_rate == 1.0
    assert args.seed == 0
    assert isinstance(args.seed, int)


def test_parse_args_accepts_sampling_flags(tmp_path: Path):
    args = build_wiki_bio_corpus.parse_args(
        ["--output", str(tmp_path / "bios.txt"), "--sample-rate", "0.25", "--seed", "-3"]
    )
    assert args.sample_rate == 0.25
    assert args.seed == -3


# --- AC3: repeated runs and different seeds ----------------------------------------------------------------------


def test_build_corpus_same_seed_and_rate_write_identical_output():
    rows = bio_rows(60)
    first, second = StringIO(), StringIO()
    stats1 = build_corpus(rows, first, max_words=1_000_000, sample_rate=0.4, seed=9)
    stats2 = build_corpus(rows, second, max_words=1_000_000, sample_rate=0.4, seed=9)
    assert first.getvalue() == second.getvalue()
    assert stats1 == stats2


def test_build_corpus_selects_the_same_biographies_regardless_of_row_order():
    rows = bio_rows(60)
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    first, second = StringIO(), StringIO()
    stats_first = build_corpus(rows, first, max_words=1_000_000, sample_rate=0.4, seed=9)
    stats_second = build_corpus(shuffled, second, max_words=1_000_000, sample_rate=0.4, seed=9)
    assert first.getvalue() != ""
    assert sorted(first.getvalue().splitlines()) == sorted(second.getvalue().splitlines())
    assert stats_first == stats_second


def test_build_corpus_keeps_exactly_the_reference_selected_biographies():
    rows = bio_rows(60)
    out = StringIO()
    stats = build_corpus(rows, out, max_words=1_000_000, sample_rate=0.4, seed=9)
    expected_titles = {r["title"] for r in rows if reference_sampled(r["title"], 9, 0.4)}
    assert 0 < len(expected_titles) < len(rows)
    written_titles = {line.split(" (")[0] for line in out.getvalue().splitlines() if " (1 January 1900" in line}
    assert written_titles == expected_titles
    assert stats.articles == 60
    assert stats.sampled == stats.biographies == len(expected_titles)


def test_main_same_seed_twice_is_identical_and_different_seeds_differ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rows = bio_rows(80)
    monkeypatch.setattr(build_wiki_bio_corpus, "load_dataset_rows", lambda _config: iter(rows))

    outputs: dict[str, bytes] = {}
    for name, seed in [("a", "4"), ("b", "4"), ("c", "5")]:
        path = tmp_path / f"{name}.txt"
        assert main(["--output", str(path), "--max-words", "1000000", "--sample-rate", "0.5", "--seed", seed]) == 0
        outputs[name] = path.read_bytes()

    assert outputs["a"] == outputs["b"]
    assert outputs["a"] != outputs["c"]
    meta_a = meta_path(tmp_path / "a.txt").read_bytes()
    meta_b = meta_path(tmp_path / "b.txt").read_bytes()
    assert meta_a == meta_b


# --- AC4: sampling before biography detection, metadata ------------------------------------------------------------


def test_is_biography_is_never_called_for_unsampled_titles(monkeypatch: pytest.MonkeyPatch):
    rows = bio_rows(60)
    real = build_wiki_bio_corpus.is_biography
    checked: list[str] = []

    def spy(title: str, text: str) -> bool:
        checked.append(title)
        return real(title, text)

    monkeypatch.setattr(build_wiki_bio_corpus, "is_biography", spy)
    stats = build_corpus(rows, StringIO(), max_words=1_000_000, sample_rate=0.3, seed=2)

    expected = [r["title"] for r in rows if reference_sampled(r["title"], 2, 0.3)]
    assert 0 < len(expected) < len(rows)
    assert checked == expected
    assert stats.articles == 60
    assert stats.sampled == len(expected)


def test_sampled_counts_rows_that_passed_sampling_including_non_biographies():
    titles = synthetic_titles(100)
    rows = [{"title": t, "text": CIVIL_WAR} for t in titles]
    stats = build_corpus(rows, StringIO(), max_words=1_000_000, sample_rate=0.5, seed=1)
    assert stats.articles == 100
    assert stats.sampled == sum(reference_sampled(t, 1, 0.5) for t in titles)
    assert stats.biographies == 0


def test_unsampled_biographies_never_appear_in_output():
    # At seed 0 and rate 0.5, "Albert Einstein" is selected and "Aga Khan I" is not (see the golden values).
    rows = [
        {"title": "Albert Einstein", "text": EINSTEIN},
        {"title": "Aga Khan I", "text": AGA_KHAN},
    ]
    out = StringIO()
    stats = build_corpus(rows, out, max_words=1_000_000, sample_rate=0.5, seed=0)
    assert out.getvalue() == "".join(line + "\n" for line in EINSTEIN_LINES)
    assert (stats.articles, stats.sampled, stats.biographies) == (2, 1, 1)


def test_main_meta_records_sampling(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    assert main(["--output", str(output), "--max-words", "1000", "--sample-rate", "0.5", "--seed", "0"]) == 0

    fake_titles = ["Albert Einstein", "American Civil War", "Aga Khan I"]
    meta = json.loads(meta_path(output).read_text(encoding="utf-8"))
    assert meta["articles"] == 3
    assert meta["sampled"] == sum(reference_sampled(t, 0, 0.5) for t in fake_titles)
    assert meta["sample_rate"] == 0.5
    assert meta["seed"] == 0
    assert meta["biographies"] == 1
    assert meta["words"] == sum(len(line.split()) for line in EINSTEIN_LINES)
    assert output.read_text(encoding="utf-8").splitlines() == EINSTEIN_LINES
    # Existing keys stay in place.
    for key in ("dataset", "config", "max_words", "license", "attribution"):
        assert key in meta


def test_main_meta_records_a_non_default_seed(tmp_path: Path, fake_loader: list[str]):
    output = tmp_path / "bios.txt"
    main(["--output", str(output), "--max-words", "1000", "--sample-rate", "0.25", "--seed", "7"])
    meta = json.loads(meta_path(output).read_text(encoding="utf-8"))
    assert meta["seed"] == 7
    assert meta["sample_rate"] == 0.25
    assert meta["articles"] == 3


# --- Word limit still holds with sampling on ---------------------------------------------------------------------


def test_word_limit_is_respected_with_sampling():
    all_rows = bio_rows(200)
    kept = [r for r in all_rows if reference_sampled(r["title"], 3, 0.5)]
    assert len(kept) >= 3
    # Each kept article writes 50 words; a limit of 120 stops after the third kept biography.
    rows = RecordingRows(all_rows)  # type: ignore[arg-type]
    out = StringIO()
    stats = build_corpus(rows, out, max_words=120, sample_rate=0.5, seed=3)

    third_kept_index = all_rows.index(kept[2])
    assert rows.consumed == third_kept_index + 1
    assert stats.articles == third_kept_index + 1
    assert (stats.sampled, stats.biographies, stats.words) == (3, 3, 150)
    lines = out.getvalue().splitlines()
    assert len(lines) == 6


# --- AC5: argument validation before any download ------------------------------------------------------------------


@pytest.mark.parametrize("value", ["0", "0.0", "-0.5", "1.5", "2", "nan", "abc", "", "inf", "-inf", "-0.0", "1e-400"])
def test_invalid_sample_rate_is_an_argparse_error_before_download(tmp_path: Path, fake_loader: list[str], value: str):
    output = tmp_path / "bios.txt"
    with pytest.raises(SystemExit) as exc:
        # The "--sample-rate=VALUE" form hands values starting with "-" to the type function instead of argparse
        # treating them as options.
        main(["--output", str(output), "--max-words", "1000", f"--sample-rate={value}"])
    assert exc.value.code not in (0, None)
    assert fake_loader == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("value", ["1.5", "abc", "0.0", ""])
def test_non_integer_seed_is_an_argparse_error_before_download(tmp_path: Path, fake_loader: list[str], value: str):
    output = tmp_path / "bios.txt"
    with pytest.raises(SystemExit) as exc:
        main(["--output", str(output), "--max-words", "1000", "--seed", value])
    assert exc.value.code not in (0, None)
    assert fake_loader == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("value", ["1", "1.0", "0.5", "1e-6"])
def test_valid_sample_rates_are_accepted(tmp_path: Path, value: str):
    args = build_wiki_bio_corpus.parse_args(["--output", str(tmp_path / "bios.txt"), "--sample-rate", value])
    assert args.sample_rate == float(value)
