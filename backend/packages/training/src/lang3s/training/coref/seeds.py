"""Seed extractors that turn lexical resources into gender counts.

Sources: built-in English gendered nouns and titles, the NLTK ``names`` corpus, WordNet hypernyms, and CSV
name-frequency files with ``name,sex,count`` columns (such as the SSA baby-name files). Nothing here downloads data.
"""

import csv
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Protocol

from lang3s.training.coref.gender_counts import FEMALE, GIVEN_NAMES, HEADS, MALE, NEUTRAL, GenderData

BUILTIN_MALE = (
    "man boy father son brother husband boyfriend king prince emperor duke lord sir mr gentleman uncle nephew "
    "grandfather grandson stepfather stepson godfather monk priest actor waiter steward host hero widower "
    "bachelor groom fiance landlord headmaster chairman businessman policeman fireman salesman spokesman"
).split()
BUILTIN_FEMALE = (
    "woman girl mother daughter sister wife girlfriend queen princess empress duchess lady madam mrs ms miss "
    "aunt niece grandmother granddaughter stepmother stepdaughter godmother nun priestess actress waitress "
    "stewardess hostess heroine widow bride fiancee landlady headmistress chairwoman businesswoman policewoman "
    "spokeswoman"
).split()

_CSV_HEADER = ["name", "sex", "count"]
_SEX_SLOTS = {"m": MALE, "male": MALE, "f": FEMALE, "female": FEMALE}


class NamesCorpus(Protocol):
    def words(self, fileid: str, /) -> list[str]: ...


class Synset(Protocol):
    def name(self) -> str: ...

    def lemma_names(self) -> list[str]: ...

    def hyponyms(self) -> list["Synset"]: ...

    def closure(self, rel: Callable[["Synset"], list["Synset"]], depth: int = -1) -> Iterator["Synset"]: ...


class WordNet(Protocol):
    def synset(self, name: str, /) -> Synset | None: ...


def builtin_seeds(weight: int = 100) -> GenderData:
    """Built-in English gendered nouns and titles as head counts of ``weight``."""
    data = GenderData()
    for slot, words in ((MALE, BUILTIN_MALE), (FEMALE, BUILTIN_FEMALE)):
        for word in words:
            data.add(HEADS, word, slot, weight)
    return data


def nltk_names_seeds(names_corpus: NamesCorpus | None = None, weight: int = 1) -> GenderData:
    """Given-name counts from NLTK's ``names`` corpus; raises ``LookupError`` when its data is not installed."""
    if names_corpus is None:
        import nltk.corpus

        names_corpus = nltk.corpus.names
    data = GenderData()
    for slot, fileid in ((MALE, "male.txt"), (FEMALE, "female.txt")):
        for name in names_corpus.words(fileid):
            data.add(GIVEN_NAMES, name.lower(), slot, weight)
    return data


def wordnet_seeds(wordnet: WordNet | None = None, weight: int = 1) -> GenderData:
    """Head counts from WordNet hypernyms.

    Hyponyms of ``male.n.02`` count as male and of ``female.n.02`` as female. Other hyponyms of ``person.n.01`` get
    equal male and female counts. Artifacts, locations, and organizations count as neutral.
    """
    if wordnet is None:
        import nltk.corpus

        wordnet = nltk.corpus.wordnet
    male = _subtree(wordnet, "male.n.02")
    female = _subtree(wordnet, "female.n.02")
    gendered = {synset.name() for synset in [*male, *female]}
    person = [s for s in _subtree(wordnet, "person.n.01") if s.name() not in gendered]
    neutral = [s for root in ("artifact.n.01", "location.n.01", "organization.n.01") for s in _subtree(wordnet, root)]

    data = GenderData()
    for slots, synsets in (((MALE,), male), ((FEMALE,), female), ((MALE, FEMALE), person), ((NEUTRAL,), neutral)):
        for word in sorted(_lemmas(synsets)):
            for slot in slots:
                data.add(HEADS, word, slot, weight)
    return data


def _subtree(wordnet: WordNet, name: str) -> list[Synset]:
    root = wordnet.synset(name)
    if root is None:
        raise LookupError(f"WordNet synset {name!r} not found")
    return [root, *root.closure(lambda synset: synset.hyponyms())]


def _lemmas(synsets: Iterable[Synset]) -> set[str]:
    return {lemma.replace("_", " ").lower() for synset in synsets for lemma in synset.lemma_names()}


def csv_name_seeds(path: str | Path) -> GenderData:
    """Given-name counts from a ``name,sex,count`` CSV file, with or without a header row.

    Raises ``FileNotFoundError`` when the file is missing and ``ValueError`` naming the file and 1-based line number
    for a malformed header or row.
    """
    path = Path(path)
    data = GenderData()
    first_row = True
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        for row in reader:
            line = reader.line_num
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != len(_CSV_HEADER):
                raise ValueError(f"{path.name}, line {line}: expected 3 columns (name,sex,count), got {len(row)}")
            cells = [cell.strip() for cell in row]
            is_first_row, first_row = first_row, False
            if is_first_row and not _is_int(cells[2]):
                if [cell.lower() for cell in cells] != _CSV_HEADER:
                    raise ValueError(f"{path.name}, line {line}: expected header name,sex,count, got {','.join(cells)}")
                continue
            name, sex, count = cells
            data.add(
                GIVEN_NAMES, _parse_name(path, line, name), _parse_sex(path, line, sex), _parse_count(path, line, count)
            )
    return data


def _is_int(text: str) -> bool:
    try:
        int(text)
    except ValueError:
        return False
    return True


def _parse_name(path: Path, line: int, name: str) -> str:
    if not name:
        raise ValueError(f"{path.name}, line {line}: name is empty")
    return name.lower()


def _parse_sex(path: Path, line: int, sex: str) -> int:
    try:
        return _SEX_SLOTS[sex.lower()]
    except KeyError:
        raise ValueError(f"{path.name}, line {line}: sex must be M, F, male, or female, got {sex!r}") from None


def _parse_count(path: Path, line: int, count: str) -> int:
    try:
        value = int(count)
    except ValueError:
        raise ValueError(f"{path.name}, line {line}: count must be an integer, got {count!r}") from None
    if value < 0:
        raise ValueError(f"{path.name}, line {line}: count must not be negative, got {value}")
    return value
