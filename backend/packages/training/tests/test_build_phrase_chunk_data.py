"""Story 199: ``phrase-chunk-build-data`` turns a GUM release into training data for the phrase chunker.

``chunk_labels`` is tested on small trees bracketed the way GUM brackets them. The command runs through the
``lang3s.training`` CLI on a tiny GUM directory, whose checksum replaces that of the real release.
"""

import importlib
import json
import re
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

import pytest
from click.testing import CliRunner, Result

from lang3s.nlp.training.train_iob import read_conll_file
from lang3s.training.__main__ import cli


class Document(NamedTuple):
    split: str
    source: str
    tree: str
    # The rows of the CoNLL-U sentence as "ID FORM".
    rows: list[str]


# In the order of splits.md. Every document holds one sentence. The training documents have every label of the others.
DOCUMENTS = {
    "GUM_interview_cyclone": Document(
        "dev",
        "https://en.wikinews.org/wiki/Cyclone;_an_interview?a=b",
        "(ROOT (PRN (-LRB- -LRB-) (VP (VB see) (ADVP (RB below))) (-RRB- -RRB-)))",
        ["1 (", "2 see", "3 below", "4 )"],
    ),
    "GUM_academic_eegimaa": Document(
        "test",
        "https://example.org/eegimaa",
        "(ROOT (S (NP-SBJ (NNS Verbs)) (VP (VBP agree)) (. .)))",
        ["1 Verbs", "2 agree", "3 ."],
    ),
    "GUM_news_nasa": Document(
        "test",
        "https://en.wikinews.org/wiki/NASA",
        "(ROOT (S (NP-SBJ (NP (NNP NASA) (POS 's)) (NN shuttle)) (VP (VBD lifted) (PRT (RP off))) (. .)))",
        ["1-2 NASA's", "1 NASA", "2 's", "3 shuttle", "3.1 shuttle", "4 lifted", "5 off", "6 ."],
    ),
    "GUM_voyage_oakland": Document(
        "test",
        "https://en.wikivoyage.org/wiki/Oakland",
        "(ROOT (S (NP-SBJ (NNP Oakland)) (VP (VBZ is) (ADJP-PRD (JJ large))) (. .)))",
        ["1 Oakland", "2 is", "3 large", "4 ."],
    ),
    "GENTLE_dictionary_next": Document(
        "test2",
        "https://en.wiktionary.org/wiki/next",
        "(ROOT (NP (JJ Next) (NN word)))",
        ["1 Next", "2 word"],
    ),
    "GUM_academic_art": Document(
        "train",
        "https://dh2017.adho.org/abstracts/333/333.pdf",
        "(ROOT (S (NP-SBJ (NN Art)) (ADVP-TMP (RB never)) (VP (VBZ wears) (PRT (RP off))) (. .)))",
        ["1 Art", "2 never", "3 wears", "4 off", "5 ."],
    ),
    "GUM_academic_lighting": Document(
        "train",
        "http://iopscience.iop.org/article/10.1088/1755-1315/114/1/012003/pdf",
        "(ROOT (S (NP-SBJ (DT The) (NN light)) (VP (VBZ is) (ADJP-PRD (JJ dim))) (. .)))",
        ["1 The", "2 light", "3 is", "4 dim", "5 ."],
    ),
    "GUM_bio_galois": Document(
        "train",
        "https://en.wikipedia.org/wiki/Galois",
        "(ROOT (S (NP-SBJ (PRP He)) (VP (VBD died) (PP-TMP (IN in) (NP (CD 1832)))) (. .)))",
        ["1 He", "2 died", "3 in", "4 1832", "5 ."],
    ),
    "GUM_fiction_beast": Document(
        "train",
        "https://example.org/beast",
        "(ROOT (S (NP-SBJ (PRP She)) (VP (VBD ran)) (. .)))",
        ["1 She", "2 ran", "3 ."],
    ),
}


def conllu_sentence(rows: list[str]) -> str:
    return "".join("\t".join([*row.split(), *["_"] * 8]) + "\n" for row in rows) + "\n"


def write_gum(gum_dir: Path) -> None:
    (gum_dir / "const").mkdir(parents=True)
    (gum_dir / "dep").mkdir()
    splits = "# Splits\n\nThe following splits are used for the corpus.\n"
    for split in ("dev", "test", "test2", "train"):
        names = [name for name, document in DOCUMENTS.items() if document.split == split]
        splits += f"\n## {split}\n\n" + "".join(f"  * {name}\n" for name in names)
    (gum_dir / "splits.md").write_text(splits, encoding="utf-8")
    for name, document in DOCUMENTS.items():
        write_document(gum_dir, name, document)


def write_document(gum_dir: Path, name: str, document: Document) -> None:
    # GUM breaks a tree over several indented lines, in deep trees even between a tag and its word.
    tree = document.tree.replace(" ", "\n  ") + "\n\n"
    (gum_dir / "const" / f"{name}.ptb").write_text(tree, encoding="utf-8")
    header = f"# newdoc id = {name}\n# meta::sourceURL = {document.source}\n# sent_id = {name}-1\n"
    (gum_dir / "dep" / f"{name}.conllu").write_text(header + conllu_sentence(document.rows), encoding="utf-8")


@pytest.fixture
def build_data() -> ModuleType:
    return importlib.import_module("lang3s.training.phrase_chunk.build_data")


@pytest.fixture
def gum_dir(build_data: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tiny GUM directory that the command accepts as the supported release."""
    directory = tmp_path / "gum"
    write_gum(directory)
    monkeypatch.setattr(build_data, "RELEASE_SHA256", build_data.release_checksum(directory))
    return directory


def build(gum_dir: Path, output_dir: Path) -> Result:
    return CliRunner().invoke(
        cli, ["phrase-chunk-build-data", "--gum-dir", str(gum_dir), "--output-dir", str(output_dir)]
    )


def assert_failed_cleanly(result: Result, gum_dir: Path) -> str:
    """Check that only the GUM directory is left, and return the one line of the error."""
    assert result.exit_code == 1, result.output
    # CliRunner also reports exit code 1 for an uncaught exception, which would be a traceback for the user.
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert list(gum_dir.parent.iterdir()) == [gum_dir]
    [error] = result.stderr.splitlines()
    return error


@pytest.mark.parametrize(
    ("tree", "labels"),
    [
        pytest.param(
            "(ROOT (S (NP-SBJ (NP (DT the) (NN end)) (PP (IN of) (NP (DT the) (NN program)))) (VP (VBZ nears))))",
            "B-NP I-NP B-PP B-NP I-NP B-VP",
            id="nested-noun-phrases-are-separate",
        ),
        pytest.param(
            "(ROOT (NP (DT a) (ADJP (RB very) (JJ large)) (NN space) (NN shuttle)))",
            "B-NP I-NP I-NP I-NP I-NP",
            id="modifiers-belong-to-the-noun-phrase",
        ),
        pytest.param(
            "(ROOT (NP (NP (NNP NASA) (POS 's)) (JJ remarkable) (NN program)))",
            "B-NP B-NP I-NP I-NP",
            id="possessive-starts-a-noun-phrase",
        ),
        pytest.param("(ROOT (NP (NN flora) (CC and) (NN fauna)))", "B-NP I-NP I-NP", id="flat-coordination"),
        pytest.param(
            "(ROOT (NP (NP (DT the) (NN sea)) (, ,) (NP (DT the) (NN sky)) (CC and) (NP (DT the) (NN land))))",
            "B-NP I-NP O B-NP I-NP O B-NP I-NP",
            id="coordinated-noun-phrases",
        ),
        pytest.param(
            "(ROOT (NP-TMP (NNP April) (CD 12) (, ,) (CD 2011)))", "B-NP I-NP I-NP I-NP", id="comma-inside-a-date"
        ),
        pytest.param(
            "(ROOT (NP (NP (NNS people)) (SBAR (WHNP (WP who)) (S (VP (VBP know) (NP (PRP it)))))))",
            "B-NP B-NP B-VP B-NP",
            id="pronouns",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP It)) (VP (MD will) (VP (VB be) (ADVP-MNR (RB permanently)) (VP (VBN displayed))))"
            " (. .)))",
            "B-NP B-VP I-VP I-VP I-VP O",
            id="auxiliaries-and-adverb",
        ),
        pytest.param(
            "(ROOT (S (VP (VB do) (RB n't) (VP (VB miss) (NP (PRP it))))))", "B-VP I-VP I-VP B-NP", id="negation"
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP It)) (VP (VBZ is) (VP (VBN expected) (S (VP (TO to) (VP (VB take)"
            " (NP (NNS months)))))))))",
            "B-NP B-VP I-VP I-VP I-VP B-NP",
            id="infinitive-joins-the-verb",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP She)) (VP (VBZ has) (NP (NN time) (S (VP (TO to) (VP (VB rest))))))))",
            "B-NP B-VP B-NP B-VP I-VP",
            id="infinitive-after-a-noun",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP He)) (VP (VP (VBZ eats) (NP (NN rice))) (CC and) (VP (VBZ sleeps)))))",
            "B-NP B-VP B-NP O B-VP",
            id="coordinated-verb-phrases",
        ),
        pytest.param(
            "(ROOT (S (VP (VBN cancelled) (PP-PRP (IN because) (IN of) (NP (NN rain))))))",
            "B-VP B-PP I-PP B-NP",
            id="multiword-preposition",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP They)) (VP (VBP say) (SBAR (IN that) (S (NP-SBJ (PRP it)) (VP (VBZ works)))))))",
            "B-NP B-VP B-SBAR B-NP B-VP",
            id="subordinating-word",
        ),
        pytest.param(
            "(ROOT (NP (NP (DT a) (NN way)) (SBAR (IN for) (S (NP-SBJ (PRP us)) (VP (TO to) (VP (VB travel)))))))",
            "B-NP I-NP B-SBAR B-NP B-VP I-VP",
            id="for-with-an-infinitive",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP It)) (VP (VBZ is) (ADJP-PRD (RB very) (JJ complicated)))))",
            "B-NP B-VP B-ADJP I-ADJP",
            id="predicative-adjective",
        ),
        pytest.param(
            "(ROOT (S (ADVP-TMP (RB Eventually)) (, ,) (NP-SBJ (PRP it)) (VP (VBD lifted) (PRT (RP off)))))",
            "B-ADVP O B-NP B-VP B-PRT",
            id="adverb-and-particle",
        ),
        pytest.param(
            "(ROOT (NP (NP (NNS towns)) (SBAR (WHADVP (WRB where)) (S (NP-SBJ (PRP we)) (VP (VBP live))))))",
            "B-NP B-ADVP B-NP B-VP",
            id="where",
        ),
        pytest.param(
            "(ROOT (SQ (VBD Did) (NP-SBJ (PRP I)) (VP (VB buy) (NP (PRP it))) (. ?)))",
            "O B-NP B-VP B-NP O",
            id="auxiliary-before-the-subject",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP I)) (ADVP-TMP (RB never)) (VP (VBD met) (NP (PRP him)))))",
            "B-NP B-ADVP B-VP B-NP",
            id="adverb-before-the-first-verb",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (NNS Prices)) (VP (VBD rose) (CC and) (VBD fell))))",
            "B-NP B-VP I-VP I-VP",
            id="directly-joined-verbs",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (PRP it)) (VP (VBZ is) (RB not) (ADJP-PRD (JJ good)))))",
            "B-NP B-VP O B-ADJP",
            id="negation-without-a-following-verb",
        ),
        # GUM splits a hyphenated word in three; in CoNLL-2000 it is one word.
        pytest.param(
            "(ROOT (S (NP-SBJ (DT this) (NN source)) (VP (VBZ is) (VP (VBN cut) (HYPH -) (PRT (RP off))))))",
            "B-NP I-NP B-VP I-VP I-VP I-VP",
            id="hyphenated-verb-and-particle",
        ),
        pytest.param(
            "(ROOT (S (NP-SBJ (DT the) (NN incident)) (VP (VBD was) (VP (NN stage) (HYPH -) (VBN managed)"
            " (PP (IN by) (NP-LGS (NN police)))))))",
            "B-NP I-NP B-VP I-VP I-VP I-VP B-PP B-NP",
            id="hyphenated-participle",
        ),
        pytest.param(
            "(ROOT (S (NP (NNS ants)) (VP (VBG appearing) (S (VP (TO to) (VP (NN self) (HYPH -) (VB medicate)))))))",
            "B-NP B-VP I-VP I-VP I-VP I-VP",
            id="hyphenated-infinitive",
        ),
        pytest.param(
            "(ROOT (S (VP (TO to) (VP (VB gather) (NP (NP (NN recitation)) (HYPH -) (VP (VBN based)"
            " (NP (JJ experimental) (NN evidence))))))))",
            "B-VP I-VP B-VP I-VP I-VP B-NP I-NP",
            id="hyphenated-modifier-after-a-verb",
        ),
        pytest.param(
            "(ROOT (NP (DT a) (ADJP (RB well) (HYPH -) (TO to) (HYPH -) (VB do)) (NN family)))",
            "B-NP I-NP I-NP I-NP I-NP I-NP I-NP",
            id="hyphenated-modifier-in-a-noun-phrase",
        ),
        pytest.param(
            "(ROOT (NP (NP (JJ old) (NN charm)) (CONJP (RB as) (RB well) (IN as)) (NP (DT a) (NN view))))",
            "B-NP I-NP B-CONJP I-CONJP I-CONJP B-NP I-NP",
            id="multiword-conjunction",
        ),
        pytest.param(
            "(ROOT (S (INTJ (UH Yes)) (, ,) (NP-SBJ (PRP it)) (VP (VBZ works))))",
            "B-INTJ O B-NP B-VP",
            id="interjection",
        ),
        pytest.param(
            "(ROOT (VP (VBN identified) (LST (-LRB- [) (CD 14) (-RRB- ]))))", "B-VP O B-LST O", id="list-number"
        ),
    ],
)
def test_labels_follow_the_conll_2000_conventions(build_data: ModuleType, tree: str, labels: str) -> None:
    assert build_data.chunk_labels(tree) == labels.split()


def test_writes_the_open_documents_in_the_splits_of_gum(gum_dir: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "data"

    result = build(gum_dir, output_dir)

    assert result.exit_code == 0, result.output
    written = {split: read_conll_file(str(output_dir / f"{split}.conll")) for split in ("train", "validation", "test")}
    assert written == {
        "train": [
            (["Art", "never", "wears", "off", "."], ["B-NP", "B-ADVP", "B-VP", "B-PRT", "O"]),
            (["The", "light", "is", "dim", "."], ["B-NP", "I-NP", "B-VP", "B-ADJP", "O"]),
            (["He", "died", "in", "1832", "."], ["B-NP", "B-VP", "B-PP", "B-NP", "O"]),
        ],
        "validation": [(["(", "see", "below", ")"], ["O", "B-VP", "B-ADVP", "O"])],
        "test": [
            (["NASA", "'s", "shuttle", "lifted", "off", "."], ["B-NP", "B-NP", "I-NP", "B-VP", "B-PRT", "O"]),
            (["Oakland", "is", "large", "."], ["B-NP", "B-VP", "B-ADJP", "O"]),
        ],
    }


def test_prints_the_sentences_per_text_type_and_the_phrases_per_label(gum_dir: Path, tmp_path: Path) -> None:
    result = build(gum_dir, tmp_path / "data")

    assert result.exit_code == 0, result.output
    sentences = re.findall(r"^((?:train|validation|test) \w+) (\d+)\b", result.stdout, re.MULTILINE)
    assert {key: int(count) for key, count in sentences if count != "0"} == {
        "train academic": 2,
        "train bio": 1,
        "validation interview": 1,
        "test news": 1,
        "test voyage": 1,
    }
    phrases = re.findall(r"^([A-Z]+) (\d+)\b", result.stdout, re.MULTILINE)
    assert {label: int(count) for label, count in phrases if count != "0"} == {
        "NP": 7,
        "VP": 6,
        "ADJP": 2,
        "PP": 1,
        "ADVP": 2,
        "PRT": 2,
    }


def test_manifest_records_the_source_and_license_of_every_document(gum_dir: Path, tmp_path: Path) -> None:
    result = build(gum_dir, tmp_path / "data")

    assert result.exit_code == 0, result.output
    manifest: dict[str, Any] = json.loads((tmp_path / "data" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["release"] == "V11.1.0"
    assert manifest["annotation_license"] == "CC BY 4.0"
    expected = {
        "GUM_interview_cyclone": ("validation", "CC BY 2.5"),
        "GUM_news_nasa": ("test", "CC BY 2.5"),
        "GUM_voyage_oakland": ("test", "CC BY-SA 3.0"),
        "GUM_academic_art": ("train", "CC BY 4.0"),
        "GUM_academic_lighting": ("train", "CC BY 3.0"),
        "GUM_bio_galois": ("train", "CC BY-SA 3.0"),
    }
    assert sorted(manifest["documents"], key=lambda document: document["name"]) == [
        {"name": name, "split": split, "source": DOCUMENTS[name].source, "license": license_name, "sentences": 1}
        for name, (split, license_name) in sorted(expected.items())
    ]


def test_same_release_in_another_directory_gives_the_same_files(gum_dir: Path, tmp_path: Path) -> None:
    copy = shutil.copytree(gum_dir, tmp_path / "copy")

    outputs = [tmp_path / "first", tmp_path / "second"]
    for source, output_dir in zip((gum_dir, copy), outputs, strict=True):
        result = build(source, output_dir)
        assert result.exit_code == 0, result.output

    first, second = ({path.name: path.read_bytes() for path in output_dir.iterdir()} for output_dir in outputs)
    assert first.keys() == {"train.conll", "validation.conll", "test.conll", "manifest.json"}
    assert first == second


@pytest.mark.parametrize("file", ["splits.md", "const/GUM_news_nasa.ptb", "dep/GUM_voyage_oakland.conllu"])
def test_incomplete_release_names_the_missing_file(gum_dir: Path, tmp_path: Path, file: str) -> None:
    (gum_dir / file).unlink()

    result = build(gum_dir, tmp_path / "data")

    assert file in assert_failed_cleanly(result, gum_dir)


@pytest.mark.parametrize("file", ["splits.md", "const/GUM_news_nasa.ptb", "dep/GUM_voyage_oakland.conllu"])
def test_other_release_is_refused(gum_dir: Path, tmp_path: Path, file: str) -> None:
    with (gum_dir / file).open("a", encoding="utf-8") as changed:
        changed.write("# changed\n")

    result = build(gum_dir, tmp_path / "data")

    assert "V11.1.0" in assert_failed_cleanly(result, gum_dir)


@pytest.mark.parametrize(
    "sentences",
    [
        pytest.param([["1 Oakland", "2 is", "3 large"]], id="words"),
        pytest.param([["1 Oakland", "2 is", "3 large", "4 ."], ["1 Yes"]], id="sentences"),
    ],
)
def test_tree_and_words_that_disagree_stop_the_build(
    build_data: ModuleType, gum_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sentences: list[list[str]]
) -> None:
    text = "# meta::sourceURL = https://example.org\n" + "".join(conllu_sentence(rows) for rows in sentences)
    (gum_dir / "dep" / "GUM_voyage_oakland.conllu").write_text(text, encoding="utf-8")
    monkeypatch.setattr(build_data, "RELEASE_SHA256", build_data.release_checksum(gum_dir))

    result = build(gum_dir, tmp_path / "data")

    assert "GUM_voyage_oakland" in assert_failed_cleanly(result, gum_dir)


@pytest.mark.parametrize(
    ("name", "tree", "rows", "missing"),
    [
        pytest.param(
            "GUM_interview_cyclone",
            "(ROOT (INTJ (UH Oh) (UH yes)))",
            ["1 Oh", "2 yes"],
            ["B-INTJ", "I-INTJ"],
            id="phrase-only-in-validation",
        ),
        # Training has one-word adjective phrases, so only the label of a second word is missing.
        pytest.param(
            "GUM_voyage_oakland",
            "(ROOT (S (NP-SBJ (NNP Oakland)) (VP (VBZ is) (ADJP-PRD (RB very) (JJ large)))))",
            ["1 Oakland", "2 is", "3 very", "4 large"],
            ["I-ADJP"],
            id="label-only-in-test",
        ),
    ],
)
def test_label_missing_from_training_stops_the_build(
    build_data: ModuleType,
    gum_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    tree: str,
    rows: list[str],
    missing: list[str],
) -> None:
    write_document(gum_dir, name, DOCUMENTS[name]._replace(tree=tree, rows=rows))
    monkeypatch.setattr(build_data, "RELEASE_SHA256", build_data.release_checksum(gum_dir))

    result = build(gum_dir, tmp_path / "data")

    error = assert_failed_cleanly(result, gum_dir)
    assert [label for label in missing if label not in error] == []


def test_list_of_splits_that_is_not_utf8_is_named(gum_dir: Path, tmp_path: Path) -> None:
    with (gum_dir / "splits.md").open("ab") as splits:
        splits.write(b"\xff\n")

    result = build(gum_dir, tmp_path / "data")

    assert "splits.md" in assert_failed_cleanly(result, gum_dir)


def test_failure_while_writing_leaves_no_files(gum_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def disk_full(*_: Any, **__: Any) -> None:
        raise OSError("No space left on device")

    # Stops the build at the manifest, however it is written.
    monkeypatch.setattr(json.JSONEncoder, "iterencode", disk_full)

    result = build(gum_dir, tmp_path / "data")

    assert_failed_cleanly(result, gum_dir)


def test_existing_output_directory_is_left_alone(gum_dir: Path, tmp_path: Path) -> None:
    output_dir = tmp_path / "data"
    output_dir.mkdir()
    (output_dir / "train.conll").write_text("earlier build", encoding="utf-8")

    result = build(gum_dir, output_dir)

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert str(output_dir) in result.stderr
    assert sorted(path.name for path in tmp_path.iterdir()) == ["data", "gum"]
    assert [path.name for path in output_dir.iterdir()] == ["train.conll"]
    assert (output_dir / "train.conll").read_text(encoding="utf-8") == "earlier build"
