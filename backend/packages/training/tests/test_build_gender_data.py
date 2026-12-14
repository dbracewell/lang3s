"""Story 108: the build_gender_data command-line builder.

AC2 (deterministic merge across sources), AC4 (missing inputs raise before any model loads), AC5 (``--output`` and
``--min-count`` write sorted, versioned JSON), AC6 (temporary files only; the spaCy loader is monkeypatched).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from spacy.tokens import Doc
from spacy.vocab import Vocab

from lang3s.training.coref import build_gender_data
from lang3s.training.coref.build_gender_data import main
from lang3s.training.coref.gender_counts import GIVEN_NAMES, HEADS, GenderData


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def mary_saw_herself() -> Doc:
    return Doc(
        Vocab(),
        words=["Mary", "saw", "herself", "."],
        heads=[1, 1, 1, 1],
        deps=["nsubj", "ROOT", "dobj", "punct"],
        pos=["PROPN", "VERB", "PRON", "PUNCT"],
        lemmas=["Mary", "see", "herself", "."],
        ents=["B-PERSON", "O", "O", "O"],
    )


class FakeNlp:
    """Stands in for a loaded spaCy pipeline: every text parses to "Mary saw herself ."."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str) -> Doc:
        self.texts.append(text)
        return mary_saw_herself()

    def pipe(self, texts, **_kwargs):
        for text in texts:
            yield self(text)


@pytest.fixture
def names_csv(tmp_path: Path) -> Path:
    return write(tmp_path / "names.csv", "name,sex,count\nMary,F,10\nBob,M,2\nAlex,M,3\nAlex,F,3\n")


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(name: str):
        raise AssertionError(f"spaCy model {name!r} must not be loaded")

    monkeypatch.setattr(build_gender_data, "load_spacy_model", fail)


def test_names_csv_only_writes_versioned_json(tmp_path: Path, names_csv: Path, no_model: None):
    output = tmp_path / "out" / "gender_data.json"
    output.parent.mkdir()
    assert main(["--output", str(output), "--names-csv", str(names_csv), "--no-builtin"]) == 0
    payload = read_json(output)
    assert payload["schema_version"] == 1
    assert payload["count_order"] == ["male", "female", "neutral", "plural"]
    assert payload["min_count"] == 1
    assert payload["phrases"] == {}
    assert payload["heads"] == {}
    assert payload["given_names"] == {"alex": [3, 3, 0, 0], "bob": [2, 0, 0, 0], "mary": [0, 10, 0, 0]}


def test_min_count_filters_entries_below_n(tmp_path: Path, names_csv: Path, no_model: None):
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--names-csv", str(names_csv), "--no-builtin", "--min-count", "6"])
    payload = read_json(output)
    assert payload["min_count"] == 6
    # alex totals exactly 6 and stays; bob totals 2 and is dropped
    assert payload["given_names"] == {"alex": [3, 3, 0, 0], "mary": [0, 10, 0, 0]}


def test_output_is_sorted_and_indented(tmp_path: Path, no_model: None):
    csv = write(tmp_path / "names.csv", "Zoe,F,1\nAdam,M,1\nMia,F,1\n")
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--names-csv", str(csv), "--no-builtin"])
    text = output.read_text(encoding="utf-8")
    payload = json.loads(text)
    assert list(payload) == sorted(payload)
    assert list(payload["given_names"]) == ["adam", "mia", "zoe"]
    assert text.rstrip("\n") == json.dumps(payload, indent=2, sort_keys=True)


def test_source_order_does_not_change_output_bytes(tmp_path: Path, no_model: None):
    first = write(tmp_path / "a.csv", "Mary,F,5\nJohn,M,4\n")
    second = write(tmp_path / "b.csv", "name,sex,count\nJohn,M,1\nZed,M,9\nMary,M,1\n")
    out_ab = tmp_path / "ab.json"
    out_ba = tmp_path / "ba.json"
    main(["--output", str(out_ab), "--names-csv", str(first), "--names-csv", str(second)])
    main(["--output", str(out_ba), "--names-csv", str(second), "--names-csv", str(first)])
    assert out_ab.read_bytes() == out_ba.read_bytes()
    assert read_json(out_ab)["given_names"]["mary"] == [1, 5, 0, 0]


def test_builtin_seeds_are_included_by_default_with_seed_count(tmp_path: Path, no_model: None):
    default_out = tmp_path / "default.json"
    main(["--output", str(default_out)])
    assert read_json(default_out)["heads"]["king"] == [100, 0, 0, 0]

    weighted_out = tmp_path / "weighted.json"
    main(["--output", str(weighted_out), "--seed-count", "7"])
    assert read_json(weighted_out)["heads"]["queen"] == [0, 7, 0, 0]


def test_no_builtin_excludes_builtin_seeds(tmp_path: Path, no_model: None):
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--no-builtin"])
    payload = read_json(output)
    assert payload["heads"] == {}
    assert payload["phrases"] == {}
    assert payload["given_names"] == {}


def test_csv_counts_merge_with_builtin_seeds(tmp_path: Path, no_model: None):
    csv = write(tmp_path / "names.csv", "King,M,3\n")
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--names-csv", str(csv), "--seed-count", "5"])
    payload = read_json(output)
    assert payload["heads"]["king"] == [5, 0, 0, 0]
    assert payload["given_names"]["king"] == [3, 0, 0, 0]


def test_corpus_is_parsed_with_the_requested_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    loaded: list[str] = []
    nlp = FakeNlp()

    def fake_loader(name: str) -> FakeNlp:
        loaded.append(name)
        return nlp

    monkeypatch.setattr(build_gender_data, "load_spacy_model", fake_loader)
    corpus = write(tmp_path / "corpus.txt", "Mary saw herself.")
    output = tmp_path / "gender.json"
    assert main(["--output", str(output), "--corpus", str(corpus), "--no-builtin"]) == 0
    assert loaded == ["en_core_web_sm"]
    assert nlp.texts and all("Mary saw herself" in text for text in nlp.texts)
    payload = read_json(output)
    assert payload["phrases"] == {"mary": [0, 1, 0, 0]}
    assert payload["heads"] == {"mary": [0, 1, 0, 0]}


def test_spacy_model_option_selects_the_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    loaded: list[str] = []

    def fake_loader(name: str) -> FakeNlp:
        loaded.append(name)
        return FakeNlp()

    monkeypatch.setattr(build_gender_data, "load_spacy_model", fake_loader)
    corpus = write(tmp_path / "corpus.txt", "Mary saw herself.")
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--corpus", str(corpus), "--spacy-model", "en_core_web_trf", "--no-builtin"])
    assert loaded == ["en_core_web_trf"]


# --- AC4: missing inputs ----------------------------------------------------------------------------------------


def test_missing_names_csv_raises_file_not_found(tmp_path: Path, no_model: None):
    output = tmp_path / "gender.json"
    with pytest.raises(FileNotFoundError):
        main(["--output", str(output), "--names-csv", str(tmp_path / "missing.csv")])
    assert not output.exists()


def test_missing_corpus_raises_before_loading_a_model(tmp_path: Path, no_model: None):
    corpus = write(tmp_path / "corpus.txt", "Mary saw herself.")
    output = tmp_path / "gender.json"
    with pytest.raises(FileNotFoundError):
        main(["--output", str(output), "--corpus", str(corpus), "--corpus", str(tmp_path / "missing.txt")])
    assert not output.exists()


def test_malformed_names_csv_raises_value_error(tmp_path: Path, no_model: None):
    csv = write(tmp_path / "bad.csv", "Mary,F,10\nJohn,Q,3\n")
    output = tmp_path / "gender.json"
    with pytest.raises(ValueError, match="bad.csv"):
        main(["--output", str(output), "--names-csv", str(csv)])
    assert not output.exists()


def test_output_is_required(tmp_path: Path, names_csv: Path):
    with pytest.raises(SystemExit) as excinfo:
        main(["--names-csv", str(names_csv)])
    assert excinfo.value.code != 0


# --- AC5: runnable as a module ----------------------------------------------------------------------------------


def test_runs_as_python_module(tmp_path: Path, names_csv: Path):
    output = tmp_path / "gender.json"
    env = dict(os.environ)
    env.pop("LANG3S_ENV_FILE", None)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "lang3s.training.coref.build_gender_data",
            "--output",
            str(output),
            "--min-count",
            "3",
            "--names-csv",
            str(names_csv),
            "--no-builtin",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    payload = read_json(output)
    assert payload["schema_version"] == 1
    assert payload["min_count"] == 3
    assert payload["given_names"] == {"alex": [3, 3, 0, 0], "mary": [0, 10, 0, 0]}


# --- Review follow-ups: optional seed flags ---------------------------------------------------------------------


def _seed_data(section_key: str, slot: int) -> GenderData:
    data = GenderData()
    data.add(GIVEN_NAMES if section_key == "given_names" else HEADS, "sentinel", slot, 4)
    return data


@pytest.fixture
def fake_optional_seeds(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    calls = {"nltk_names": 0, "wordnet": 0}

    def fake_names(*_args: object, **_kwargs: object) -> GenderData:
        calls["nltk_names"] += 1
        return _seed_data("given_names", 1)

    def fake_wordnet(*_args: object, **_kwargs: object) -> GenderData:
        calls["wordnet"] += 1
        return _seed_data("heads", 2)

    monkeypatch.setattr(build_gender_data, "nltk_names_seeds", fake_names)
    monkeypatch.setattr(build_gender_data, "wordnet_seeds", fake_wordnet)
    return calls


def test_optional_seeds_are_not_used_without_flags(tmp_path: Path, no_model: None, fake_optional_seeds: dict):
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--no-builtin"])
    assert fake_optional_seeds == {"nltk_names": 0, "wordnet": 0}
    assert read_json(output)["given_names"] == {}


def test_nltk_names_flag_merges_names_seeds(tmp_path: Path, no_model: None, fake_optional_seeds: dict):
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--no-builtin", "--nltk-names"])
    assert fake_optional_seeds == {"nltk_names": 1, "wordnet": 0}
    payload = read_json(output)
    assert payload["given_names"] == {"sentinel": [0, 4, 0, 0]}
    assert payload["heads"] == {}


def test_wordnet_flag_merges_wordnet_seeds(tmp_path: Path, no_model: None, fake_optional_seeds: dict):
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--no-builtin", "--wordnet"])
    assert fake_optional_seeds == {"nltk_names": 0, "wordnet": 1}
    payload = read_json(output)
    assert payload["heads"] == {"sentinel": [0, 0, 4, 0]}
    assert payload["given_names"] == {}


def test_both_optional_seed_flags_merge_with_csv(tmp_path: Path, no_model: None, fake_optional_seeds: dict):
    csv = write(tmp_path / "names.csv", "Sentinel,M,1\n")
    output = tmp_path / "gender.json"
    main(["--output", str(output), "--no-builtin", "--nltk-names", "--wordnet", "--names-csv", str(csv)])
    assert fake_optional_seeds == {"nltk_names": 1, "wordnet": 1}
    payload = read_json(output)
    assert payload["given_names"] == {"sentinel": [1, 4, 0, 0]}
    assert payload["heads"] == {"sentinel": [0, 0, 4, 0]}


# --- Review follow-ups: invalid numeric options -----------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [["--min-count", "0"], ["--min-count", "-1"], ["--seed-count", "-1"]],
    ids=["min-count-zero", "min-count-negative", "seed-count-negative"],
)
def test_invalid_counts_are_rejected_by_argparse(tmp_path: Path, no_model: None, extra: list[str]):
    output = tmp_path / "gender.json"
    with pytest.raises(SystemExit) as excinfo:
        main(["--output", str(output), *extra])
    assert excinfo.value.code not in (0, None)
    assert not output.exists()


# --- Review follow-ups: output location -------------------------------------------------------------------------


def test_missing_output_parent_directories_are_created(tmp_path: Path, names_csv: Path, no_model: None):
    output = tmp_path / "nested" / "deeper" / "out.json"
    assert main(["--output", str(output), "--names-csv", str(names_csv), "--no-builtin"]) == 0
    assert read_json(output)["given_names"]["mary"] == [0, 10, 0, 0]
