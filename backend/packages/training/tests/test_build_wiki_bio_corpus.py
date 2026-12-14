"""Story 117: the build_wiki_bio_corpus command that regenerates the Wikipedia biography corpus.

AC1 (biography paragraphs of at least 20 words, one normalized paragraph per line, stop at ``--max-words``),
AC2 (biography lead detection), AC3 (``PATH.meta.json`` metadata and attribution), AC4 (atomic writes and
``--max-words`` validation before any download), AC5 (``datasets`` declared and imported lazily), AC6 (offline tests
with a fake dataset loader).
"""

import json
import os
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
