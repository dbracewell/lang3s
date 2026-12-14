"""Story 108: seed extractors for built-in nouns, NLTK names, WordNet hypernyms, and CSV name-frequency files.

AC3 (seed sources), AC4 (missing files and malformed CSV raise clear errors), AC6 (offline: fake corpus readers
and temporary files only, never an NLTK download).
"""

import re
from collections.abc import Callable, Iterator
from pathlib import Path

import nltk
import pytest

from lang3s.training.coref.seeds import builtin_seeds, csv_name_seeds, nltk_names_seeds, wordnet_seeds

# --- built-in seeds ---------------------------------------------------------------------------------------------


def test_builtin_seeds_cover_gendered_nouns_and_titles():
    data = builtin_seeds()
    for word in ["man", "king", "father"]:
        assert data.heads[word] == [100, 0, 0, 0], word
    for word in ["woman", "queen", "mother"]:
        assert data.heads[word] == [0, 100, 0, 0], word


def test_builtin_seeds_use_the_given_weight():
    data = builtin_seeds(weight=7)
    assert data.heads["king"] == [7, 0, 0, 0]
    assert data.heads["queen"] == [0, 7, 0, 0]


def test_builtin_seed_keys_are_lowercase():
    data = builtin_seeds()
    assert all(key == key.lower() for key in data.heads)


# --- NLTK names -------------------------------------------------------------------------------------------------


class FakeNamesCorpus:
    def __init__(self, male: list[str], female: list[str]) -> None:
        self._files = {"male.txt": male, "female.txt": female}

    def words(self, fileid: str) -> list[str]:
        return list(self._files[fileid])


def test_nltk_names_seeds_put_lowercased_names_in_given_names():
    corpus = FakeNamesCorpus(male=["John", "Robert"], female=["Mary", "Alice"])
    data = nltk_names_seeds(corpus)
    assert data.given_names == {
        "john": [1, 0, 0, 0],
        "robert": [1, 0, 0, 0],
        "mary": [0, 1, 0, 0],
        "alice": [0, 1, 0, 0],
    }
    assert data.heads == {}
    assert data.phrases == {}


def test_nltk_names_seeds_count_ambiguous_names_in_both_slots_with_weight():
    corpus = FakeNamesCorpus(male=["Jordan"], female=["Jordan"])
    data = nltk_names_seeds(corpus, weight=3)
    assert data.given_names == {"jordan": [3, 3, 0, 0]}


def test_nltk_names_seeds_raise_lookup_error_when_data_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from nltk.corpus.reader import WordListCorpusReader
    from nltk.corpus.util import LazyCorpusLoader

    def no_download(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("nltk_names_seeds must never download data")

    monkeypatch.setattr(nltk, "download", no_download)
    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    monkeypatch.setattr(nltk.corpus, "names", LazyCorpusLoader("names", WordListCorpusReader, r"(?!\.).*\.txt"))
    with pytest.raises(LookupError):
        nltk_names_seeds()


# --- WordNet ----------------------------------------------------------------------------------------------------


class FakeSynset:
    def __init__(self, name: str, lemmas: list[str], hyponyms: list["FakeSynset"] | None = None) -> None:
        self._name = name
        self._lemmas = lemmas
        self._hyponyms = hyponyms or []

    def name(self) -> str:
        return self._name

    def lemma_names(self) -> list[str]:
        return list(self._lemmas)

    def hyponyms(self) -> list["FakeSynset"]:
        return list(self._hyponyms)

    def closure(self, rel: Callable[["FakeSynset"], list["FakeSynset"]], depth: int = -1) -> Iterator["FakeSynset"]:
        # Same contract as nltk's Synset.closure: breadth-first, excludes self, no repeats.
        seen = {self._name}
        queue = [(s, 1) for s in rel(self)]
        while queue:
            synset, level = queue.pop(0)
            if synset._name in seen:
                continue
            seen.add(synset._name)
            yield synset
            if depth < 0 or level < depth:
                queue.extend((child, level + 1) for child in rel(synset))


class FakeWordNet:
    def __init__(self) -> None:
        schoolboy = FakeSynset("schoolboy.n.01", ["schoolboy"])
        boy = FakeSynset("male_child.n.01", ["boy", "male_child"], [schoolboy])
        male = FakeSynset("male.n.02", ["male", "male_person"], [boy])
        girl = FakeSynset("girl.n.01", ["girl"])
        female = FakeSynset("female.n.02", ["female", "female_person"], [girl])
        doctor = FakeSynset("doctor.n.01", ["doctor", "medical_doctor"])
        person = FakeSynset("person.n.01", ["person", "individual"], [male, female, doctor])
        drill = FakeSynset("power_drill.n.01", ["power_drill"])
        artifact = FakeSynset("artifact.n.01", ["artifact"], [FakeSynset("tool.n.01", ["tool"], [drill])])
        location = FakeSynset("location.n.01", ["location"], [FakeSynset("city.n.01", ["City"])])
        organization = FakeSynset("organization.n.01", ["organization"], [FakeSynset("company.n.01", ["company"])])
        self._synsets = {s.name(): s for s in [male, female, person, artifact, location, organization]}

    def synset(self, name: str) -> FakeSynset:
        return self._synsets[name]


def test_wordnet_seeds_label_male_and_female_hyponyms():
    data = wordnet_seeds(FakeWordNet(), weight=2)
    assert data.heads["boy"] == [2, 0, 0, 0]
    assert data.heads["schoolboy"] == [2, 0, 0, 0]
    assert data.heads["girl"] == [0, 2, 0, 0]


def test_wordnet_seeds_lowercase_and_replace_underscores():
    data = wordnet_seeds(FakeWordNet())
    assert "male child" in data.heads
    assert "power drill" in data.heads
    assert "city" in data.heads
    assert not any("_" in key or key != key.lower() for key in data.heads)


def test_wordnet_seeds_split_other_person_hyponyms_between_male_and_female():
    data = wordnet_seeds(FakeWordNet(), weight=2)
    for word in ["doctor", "medical doctor"]:
        male, female, neutral, plural = data.heads[word]
        assert male == female > 0, word
        assert neutral == plural == 0, word


def test_wordnet_seeds_label_artifacts_locations_and_organizations_neutral():
    data = wordnet_seeds(FakeWordNet(), weight=4)
    for word in ["tool", "power drill", "city", "company"]:
        assert data.heads[word] == [0, 0, 4, 0], word


def test_wordnet_seeds_only_fill_heads():
    data = wordnet_seeds(FakeWordNet())
    assert data.phrases == {}
    assert data.given_names == {}


# --- CSV name-frequency files -----------------------------------------------------------------------------------


def write(tmp_path: Path, text: str, name: str = "names.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_csv_with_header_seeds_given_names(tmp_path: Path):
    path = write(tmp_path, "name,sex,count\nMary,F,10\nJohn,M,7\n")
    data = csv_name_seeds(path)
    assert data.given_names == {"mary": [0, 10, 0, 0], "john": [7, 0, 0, 0]}
    assert data.heads == {}
    assert data.phrases == {}


def test_csv_header_is_case_insensitive(tmp_path: Path):
    path = write(tmp_path, "Name,SEX,Count\nMary,F,10\n")
    assert csv_name_seeds(path).given_names == {"mary": [0, 10, 0, 0]}


def test_headerless_ssa_file_is_accepted(tmp_path: Path):
    path = write(tmp_path, "Mary,F,7065\nAnna,F,2604\nJohn,M,9655\n", name="yob1880.txt")
    data = csv_name_seeds(path)
    assert data.given_names == {"mary": [0, 7065, 0, 0], "anna": [0, 2604, 0, 0], "john": [9655, 0, 0, 0]}


def test_sex_values_are_case_insensitive_and_accept_long_forms(tmp_path: Path):
    path = write(tmp_path, "name,sex,count\nAlex,male,3\nAlex,FEMALE,4\nSam,m,1\nSam,f,2\n")
    assert csv_name_seeds(path).given_names == {"alex": [3, 4, 0, 0], "sam": [1, 2, 0, 0]}


def test_repeated_names_are_summed(tmp_path: Path):
    path = write(tmp_path, "Mary,F,5\nMARY,F,6\nmary,M,2\n")
    assert csv_name_seeds(path).given_names == {"mary": [2, 11, 0, 0]}


def test_zero_count_is_allowed(tmp_path: Path):
    path = write(tmp_path, "Mary,F,0\nJohn,M,1\n")
    data = csv_name_seeds(path)
    assert data.given_names["john"] == [1, 0, 0, 0]
    assert data.given_names.get("mary", [0, 0, 0, 0]) == [0, 0, 0, 0]


def test_missing_csv_raises_file_not_found(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        csv_name_seeds(tmp_path / "missing.csv")


def _assert_value_error_names_file_and_line(path: Path, line: int) -> None:
    with pytest.raises(ValueError) as excinfo:
        csv_name_seeds(path)
    message = str(excinfo.value)
    assert path.name in message
    assert re.search(rf"\b{line}\b", message), message


def test_wrong_column_count_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "name,sex,count\nMary,F,10\nJohn,M\n", name="short.csv")
    _assert_value_error_names_file_and_line(path, 3)


def test_extra_columns_raise_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "Mary,F,10,extra\n", name="wide.csv")
    _assert_value_error_names_file_and_line(path, 1)


def test_unknown_sex_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "name,sex,count\nMary,F,10\nJohn,M,3\nPat,X,4\n", name="sex.csv")
    _assert_value_error_names_file_and_line(path, 4)


def test_non_integer_count_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "Mary,F,10\nJohn,M,many\n", name="count.csv")
    _assert_value_error_names_file_and_line(path, 2)


def test_negative_count_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "name,sex,count\nMary,F,-5\n", name="negative.csv")
    _assert_value_error_names_file_and_line(path, 2)


def test_wrong_header_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "name,gender,count\nMary,F,10\n", name="header.csv")
    _assert_value_error_names_file_and_line(path, 1)


# --- Review follow-ups ------------------------------------------------------------------------------------------


def test_wordnet_seeds_raise_lookup_error_when_data_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from nltk.corpus.reader import WordNetCorpusReader
    from nltk.corpus.util import LazyCorpusLoader

    def no_download(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("wordnet_seeds must never download data")

    monkeypatch.setattr(nltk, "download", no_download)
    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    monkeypatch.setattr(nltk.corpus, "wordnet", LazyCorpusLoader("wordnet", WordNetCorpusReader, None))
    with pytest.raises(LookupError):
        wordnet_seeds()


def test_empty_name_cell_raises_value_error_with_location(tmp_path: Path):
    path = write(tmp_path, "Mary,F,10\n,F,10\n", name="blank_name.csv")
    _assert_value_error_names_file_and_line(path, 2)


def test_utf8_bom_before_header_is_ignored(tmp_path: Path):
    path = write(tmp_path, "\ufeffname,sex,count\nMary,F,5\n", name="bom.csv")
    assert csv_name_seeds(path).given_names == {"mary": [0, 5, 0, 0]}


def test_utf8_bom_before_headerless_row_is_ignored(tmp_path: Path):
    path = write(tmp_path, "\ufeffMary,F,5\n", name="bom.txt")
    assert csv_name_seeds(path).given_names == {"mary": [0, 5, 0, 0]}


def test_blank_lines_before_header_are_skipped(tmp_path: Path):
    path = write(tmp_path, "\n\nname,sex,count\nMary,F,5\n", name="leading_blank.csv")
    assert csv_name_seeds(path).given_names == {"mary": [0, 5, 0, 0]}


def test_header_after_the_first_data_row_is_rejected(tmp_path: Path):
    path = write(tmp_path, "Mary,F,5\nname,sex,count\n", name="late_header.csv")
    _assert_value_error_names_file_and_line(path, 2)
