"""Story 201: ``phrase-chunk-label-data`` labels English Wikinews sentences with the configured LLM.

``label_sentence`` is tested on small sentences with the annotation of ``en_core_web_sm``. The command runs through the
``lang3s.training`` CLI. The real agent talks to a chat completions server on localhost, and the articles and the spaCy
pipeline are stand-ins. The first letter of a word decides its part of speech, and so its phrase.
"""

import importlib
import json
import re
import socket
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import groupby
from pathlib import Path
from typing import Any, NamedTuple

import datasets
import openai._base_client
import pytest
import spacy
from click.testing import CliRunner, Result
from pydantic import SecretStr
from spacy.language import Language
from spacy.tokens import Doc

from lang3s.core import config
from lang3s.nlp.pipeline.spacy import CoreLanguageProcessor
from lang3s.training.__main__ import cli
from lang3s.training.event.dataset import read_conll, write_conll

type LabeledSentence = tuple[list[str], list[str]]

# --- rules on the parse ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parse", "labels"),
    [
        pytest.param(
            "The/DT/DET/det/2 old/JJ/ADJ/amod/2 man/NN/NOUN/nsubj/3 bought/VBD/VERB/ROOT/3 a/DT/DET/det/6 "
            "stone/NN/NOUN/compound/6 house/NN/NOUN/dobj/3 ././PUNCT/punct/3",
            "B-NP I-NP I-NP B-VP B-NP I-NP I-NP O",
            id="noun-and-verb-phrases",
        ),
        pytest.param(
            "She/PRP/PRON/nsubj/1 lives/VBZ/VERB/ROOT/1 in/IN/ADP/prep/1 the/DT/DET/det/4 city/NN/NOUN/pobj/2 "
            "././PUNCT/punct/1",
            "B-NP B-VP B-PP B-NP I-NP O",
            id="preposition",
        ),
        pytest.param(
            "He/PRP/PRON/nsubjpass/4 has/VBZ/AUX/aux/4 not/RB/PART/neg/4 been/VBN/AUX/auxpass/4 "
            "seen/VBN/VERB/ROOT/4 ././PUNCT/punct/4",
            "B-NP B-VP I-VP I-VP I-VP O",
            id="auxiliaries-and-negation",
        ),
        pytest.param(
            "NASA/NNP/PROPN/poss/2 's/POS/PART/case/0 shuttle/NN/NOUN/nsubj/3 landed/VBD/VERB/ROOT/3 ././PUNCT/punct/3",
            "B-NP B-NP I-NP B-VP O",
            id="possessive-ending",
        ),
        pytest.param(
            "They/PRP/PRON/nsubj/1 say/VBP/VERB/ROOT/1 that/IN/SCONJ/mark/4 it/PRP/PRON/nsubj/4 "
            "works/VBZ/VERB/ccomp/1 ././PUNCT/punct/1",
            "B-NP B-VP B-SBAR B-NP B-VP O",
            id="subordinating-word",
        ),
        pytest.param(
            "He/PRP/PRON/nsubj/1 wants/VBZ/VERB/ROOT/1 to/TO/PART/aux/3 buy/VB/VERB/xcomp/1 a/DT/DET/det/5 "
            "car/NN/NOUN/dobj/3 ././PUNCT/punct/1",
            "B-NP B-VP I-VP I-VP B-NP I-NP O",
            id="infinitive-joins-the-verb",
        ),
        pytest.param(
            "The/DT/DET/det/1 plane/NN/NOUN/nsubj/2 took/VBD/VERB/ROOT/2 off/RP/ADP/prt/2 ././PUNCT/punct/2",
            "B-NP I-NP B-VP B-PRT O",
            id="particle",
        ),
        pytest.param(
            "It/PRP/PRON/nsubj/1 is/VBZ/AUX/ROOT/1 very/RB/ADV/advmod/3 large/JJ/ADJ/acomp/1 ././PUNCT/punct/1",
            "B-NP B-VP B-ADJP I-ADJP O",
            id="predicate-adjective",
        ),
        pytest.param(
            "Did/VBD/AUX/aux/2 he/PRP/PRON/nsubj/2 buy/VB/VERB/ROOT/2 it/PRP/PRON/dobj/2 ?/./PUNCT/punct/2",
            "O B-NP B-VP B-NP O",
            id="auxiliary-before-the-subject",
        ),
        pytest.param(
            "He/PRP/PRON/nsubj/1 bought/VBD/VERB/ROOT/1 apples/NNS/NOUN/dobj/1 ,/,/PUNCT/punct/2 "
            "a/DT/DET/det/5 pear/NN/NOUN/conj/2 and/CC/CCONJ/cc/5 the/DT/DET/det/8 bread/NN/NOUN/conj/5 "
            "././PUNCT/punct/1",
            "B-NP B-VP B-NP O B-NP I-NP O B-NP I-NP O",
            id="coordinated-noun-phrases",
        ),
        pytest.param(
            "The/DT/DET/det/1 mayor/NN/NOUN/nsubj/6 (/-LRB-/PUNCT/punct/1 a/DT/DET/det/4 farmer/NN/NOUN/appos/1 "
            ")/-RRB-/PUNCT/punct/1 resigned/VBD/VERB/ROOT/6 ././PUNCT/punct/6",
            "B-NP I-NP O B-NP I-NP O B-VP O",
            id="brackets",
        ),
        pytest.param(
            "The/DT/DET/det/1 man/NN/NOUN/nsubj/5 who/WP/PRON/nsubj/3 sold/VBD/VERB/relcl/1 it/PRP/PRON/dobj/3 "
            "left/VBD/VERB/ROOT/5 ././PUNCT/punct/5",
            "B-NP I-NP B-NP B-VP B-NP B-VP O",
            id="relative-clause",
        ),
        pytest.param(
            "He/PRP/PRON/nsubj/1 left/VBD/VERB/ROOT/1 in/IN/ADP/prep/1 order/NN/NOUN/pobj/2 to/TO/PART/aux/5 "
            "rest/VB/VERB/acl/3 ././PUNCT/punct/1",
            "B-NP B-VP B-SBAR O B-VP I-VP O",
            id="in-order-to",
        ),
        pytest.param(
            "He/PRP/PRON/nsubj/1 sold/VBD/VERB/ROOT/1 cars/NNS/NOUN/dobj/1 as/RB/ADV/advmod/5 well/RB/ADV/advmod/5 "
            "as/IN/ADP/cc/2 boats/NNS/NOUN/conj/2 ././PUNCT/punct/1",
            "B-NP B-VP B-NP B-CONJP I-CONJP I-CONJP B-NP O",
            id="multiword-conjunction",
        ),
        pytest.param(
            "He/PRP/PRON/nsubj/1 decided/VBD/VERB/ROOT/1 not/RB/PART/neg/4 to/TO/PART/aux/4 go/VB/VERB/xcomp/1 "
            "././PUNCT/punct/1",
            "B-NP B-VP O B-VP I-VP O",
            id="negated-infinitive",
        ),
        pytest.param(
            "A/DT/DET/det/1 man/NN/NOUN/nsubj/2 arrived/VBD/VERB/ROOT/2 who/WP/PRON/nsubj/4 sold/VBD/VERB/relcl/1 "
            "it/PRP/PRON/dobj/4 ././PUNCT/punct/2",
            "B-NP I-NP B-VP B-NP B-VP B-NP O",
            id="crossing-relations",
        ),
    ],
)
def test_parse_gives_the_conll_2000_labels(parse: str, labels: str) -> None:
    rules = importlib.import_module("lang3s.training.phrase_chunk.parse_rules")
    words, tags, pos, deps, heads = zip(*(token.rsplit("/", 4) for token in parse.split()), strict=True)
    columns = {"words": words, "tags": tags, "pos": pos, "deps": deps, "heads": map(int, heads)}
    # Unlike an empty vocabulary, this one gives tokens their lowercase form.
    doc = Doc(spacy.blank("en").vocab, **{name: list(values) for name, values in columns.items()})

    assert rules.label_sentence(doc[:]) == labels.split()


# --- stand-ins for the sentences, the parser and the LLM -----------------------------------------------------------

PARTS_OF_SPEECH = {"a": ("DT", "DET"), "n": ("NN", "NOUN"), "v": ("VBD", "VERB"), "p": ("IN", "ADP")}
QUOTES = ('"', "”")
API_KEY = "sk-secret-key-201"
MODEL = "test/labeler-7B"
LICENSE = "Model License 4.0"


class Response(NamedTuple):
    status: int
    content_type: str = "application/json"
    # Some servers repeat the key they refuse.
    body: str = json.dumps({"error": {"message": f"Refused the key {API_KEY}"}})


def make_words(pattern: str, name: str) -> str:
    """Return a sentence with a word for each letter of ``pattern``. No other sentence has these words."""
    parts = [
        f"{part}{name}{chr(97 + index // 26)}{chr(97 + index % 26)}" if part in PARTS_OF_SPEECH else part
        for index, part in enumerate(pattern.split())
    ]
    return " ".join(parts)


def labeled(sentence: str) -> LabeledSentence:
    """The labels that the rules give, too."""
    words = sentence.split()
    labels: list[str] = []
    for word in words:
        inside = word[0] == "n" and labels and labels[-1] == "B-NP" and words[len(labels) - 1][0] == "a"
        phrase = {"a": "B-NP", "n": "I-NP" if inside else "B-NP", "v": "B-VP", "p": "B-PP"}
        labels.append(phrase.get(word[0], "O"))
    return words, labels


def answer(words: Sequence[str], labels: Sequence[str]) -> str:
    phrase = 0
    keys: list[tuple[int, str]] = []
    for label in labels:
        phrase += label.startswith("B-")
        keys.append((phrase, label[2:] or "O"))
    lines = groupby(zip(keys, words, strict=True), key=lambda pair: pair[0])
    return "\n".join(f"{label}\t{' '.join(word for _, word in group)}" for (_, label), group in lines)


@Language.component("letter_parser")
def letter_parser(doc: Doc) -> Doc:
    """A sentence ends at ".", "!" or "?" with the quote after it, or where the text ends."""
    words = [token.text for token in doc]
    tags, pos, deps = ([""] * len(words) for _ in range(3))
    heads: list[int] = []
    start = 0
    for end in range(1, len(words) + 1):
        closes = words[end - 1] in (".", "!", "?") or (
            words[end - 1] in QUOTES and end > 1 and words[end - 2] in (".", "!", "?")
        )
        if end < len(words) and not (closes and words[end] not in QUOTES):
            continue
        span = range(start, end)
        start = end
        verbs = [index for index in span if words[index][0] == "v"]
        nouns = [index for index in span if words[index][0] == "n"]
        root = (verbs or nouns or [span[0]])[0]
        for index in span:
            letter = words[index][0]
            tags[index], pos[index] = PARTS_OF_SPEECH.get(letter, (".", "PUNCT"))
            head, deps[index] = root, "punct"
            before = next((other for other in range(index - 1, span[0] - 1, -1) if words[other][0] != "a"), None)
            if letter == "a":
                head, deps[index] = next((noun for noun in nouns if noun > index), root), "det"
            elif letter == "p":
                # The prepositional phrase of a subject belongs to the subject.
                head, deps[index] = before if before in nouns and index < root else root, "prep"
            elif letter == "n" and before is not None and words[before][0] == "p":
                head, deps[index] = before, "pobj"
            elif letter == "n":
                deps[index] = "nsubj" if index < root else "dobj"
            if index == root:
                head, deps[index] = index, "ROOT"
            heads.append(head)
    spaces = [bool(token.whitespace_) for token in doc]
    return Doc(doc.vocab, words=words, spaces=spaces, tags=tags, pos=pos, deps=deps, heads=heads)


class Llm:
    """An OpenAI-compatible server. It answers with the labels of the rules unless ``answers`` has another answer."""

    def __init__(self) -> None:
        self.answers: dict[str, str] = {}
        self.prompts: list[tuple[str, str]] = []
        """The sentence of every request and the text of all its messages."""
        self.answered: list[str] = []
        self.answers_left: int | None = None
        """After that many answers every request fails with ``failure``."""
        self.failure = Response(500)
        self.delay = 0.0
        self.active = self.most_active = 0
        self._lock = threading.Lock()

    def respond(self, messages: list[dict[str, Any]]) -> Response | dict[str, Any]:
        prompt = next(message["content"] for message in reversed(messages) if message["role"] == "user")
        sentence = prompt.rstrip().splitlines()[-1]
        with self._lock:
            number = len(self.prompts)
            self.prompts.append((sentence, "\n".join(str(message["content"]) for message in messages)))
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        # With several requests at a time, every other answer comes after a later one.
        time.sleep(self.delay * (number % 2 == 0))
        with self._lock:
            self.active -= 1
            if self.answers_left == 0:
                return self.failure
            if self.answers_left is not None:
                self.answers_left -= 1
            self.answered.append(sentence)
        content = self.answers.get(sentence, answer(*labeled(sentence)))
        choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}
        return {"id": "1", "object": "chat.completion", "created": 1, "model": MODEL, "choices": [choice]}


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> Iterator[Llm]:
    """The configured LLM. The client retries a failed request without a pause."""
    fake = Llm()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            response = fake.respond(body["messages"])
            if not isinstance(response, Response):
                response = Response(200, body=json.dumps(response))
            payload = response.body.encode()
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    monkeypatch.setattr(config, "agent_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr(config, "agent_model", MODEL)
    monkeypatch.setattr(config, "agent_api_key", SecretStr(API_KEY))
    monkeypatch.setattr(openai._base_client, "INITIAL_RETRY_DELAY", 0.0)
    yield fake
    server.shutdown()
    server.server_close()
    thread.join()


# --- the workspace -----------------------------------------------------------------------------------------------

TRAIN = [make_words("a n v a n .", "train"), make_words("a n v p a n .", "teach")]
VALIDATION = [make_words("a n v a n .", "check"), make_words("a n v p a n .", "judge")]
TEST = [make_words("a n v a n .", "exam"), make_words("n v p a n .", "quiz")]
DOCUMENTS = [
    # The names that the addresses stand for are the titles below.
    ("GUM_news_flood", "train", "https://en.wikinews.org/wiki/Flood%2C_then_%27calm%27"),
    ("GUM_interview_peres", "validation", "https://en.wikinews.org/wiki/Peres_on_peace#The_future"),
    ("GUM_news_nasa", "test", "https://en.wikinews.org/wiki/NASA_lands_shuttle"),
    ("GUM_bio_village", "test", "https://en.wikipedia.org/wiki/Quiet_village"),
]


class Workspace(NamedTuple):
    root: Path
    articles: list[dict[str, str]]

    @property
    def gum_dir(self) -> Path:
        return self.root / "gum"

    @property
    def output_dir(self) -> Path:
        return self.root / "labeled"

    @property
    def progress_dir(self) -> Path:
        return self.root / ".labeled.partial"

    def add(self, *lines: str, title: str = "") -> None:
        number = len(self.articles)
        address = f"https://en.wikinews.org/wiki?curid={number}"
        self.articles.append({"title": title or f"Article {number}", "url": address, "text": "\n".join(lines)})

    def add_sentences(self, count: int) -> list[str]:
        """Add one article for each of ``count`` new sentences, and return the sentences."""
        sentences = [make_words("a n v p a n .", f"story{chr(97 + index)}") for index in range(count)]
        for sentence in sentences:
            self.add(sentence)
        return sentences

    def label(self, *options: str, output_dir: Path | None = None) -> Result:
        directories = ["--gum-data-dir", str(self.gum_dir), "--output-dir", str(output_dir or self.output_dir)]
        return CliRunner().invoke(cli, ["phrase-chunk-label-data", *directories, "--llm-license", LICENSE, *options])

    def written(self) -> list[LabeledSentence]:
        return read_conll(self.output_dir / "train.conll")


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    """GUM data as ``phrase-chunk-build-data`` writes it, no articles yet, and the stand-ins for them and the parser."""
    workspace = Workspace(tmp_path, [])
    for split, sentences in (("train", TRAIN), ("validation", VALIDATION), ("test", TEST)):
        write_conll([labeled(sentence) for sentence in sentences], workspace.gum_dir / f"{split}.conll")
    documents = [
        {"name": name, "split": split, "source": source, "license": "CC BY 2.5", "sentences": 1}
        for name, split, source in DOCUMENTS
    ]
    (workspace.gum_dir / "manifest.json").write_text(json.dumps({"corpus": "GUM", "documents": documents}))

    def load_dataset(path: str, *_: Any, revision: str, split: str, streaming: bool = False, **__: Any) -> Any:
        assert (path, split) == ("izumi-lab/wikinews-en-20230728", "train")
        assert revision == "682cb1079b7b726cdb337275b2343043d10f9fd6"
        rows = datasets.Dataset.from_list(workspace.articles)
        return rows.to_iterable_dataset() if streaming else rows

    nlp = spacy.blank("en")
    nlp.add_pipe("letter_parser")
    monkeypatch.setattr(datasets, "load_dataset", load_dataset)
    monkeypatch.setattr(CoreLanguageProcessor, "get_pipeline", lambda _, language: {"en": nlp}[language])
    return workspace


def assert_exits_with_error(result: Result) -> str:
    """Return the error message. An uncaught exception, a traceback for the user, also gives exit code 1."""
    assert result.exit_code == 1, result.output
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert "Error: " in result.stderr
    return result.stderr


def counts(result: Result) -> list[str]:
    reasons = "kept|words changed|unreadable answer|unknown label|differs from the rules"
    return re.findall(rf"^(?:{reasons}) \d+$", result.stdout, re.MULTILINE)


# --- the data ----------------------------------------------------------------------------------------------------


def test_writes_the_labeled_sentences_and_a_manifest(workspace: Workspace, llm: Llm) -> None:
    sentences = workspace.add_sentences(3)

    result = workspace.label("--seed", "3")

    assert result.exit_code == 0, result.output
    assert sorted(workspace.written()) == sorted(labeled(sentence) for sentence in sentences)
    assert counts(result) == [
        "kept 3",
        "words changed 0",
        "unreadable answer 0",
        "unknown label 0",
        "differs from the rules 0",
    ]
    assert set(workspace.root.iterdir()) == {workspace.gum_dir, workspace.output_dir}
    assert {path.name for path in workspace.output_dir.iterdir()} == {"train.conll", "manifest.json"}
    manifest = json.loads((workspace.output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "en.wikinews.org" in manifest.pop("source")
    rejected = ("words changed", "unreadable answer", "unknown label", "differs from the rules")
    assert manifest == {
        "dataset": "izumi-lab/wikinews-en-20230728",
        "revision": "682cb1079b7b726cdb337275b2343043d10f9fd6",
        "license": "CC BY 2.5",
        "llm": {"name": MODEL, "license": LICENSE},
        "validation_f1": 100.0,
        "kept": 3,
        "rejected": dict.fromkeys(rejected, 0),
        "seed": 3,
    }


def test_keeps_only_unchanged_sentences_that_agree_with_the_rules(workspace: Workspace, llm: Llm) -> None:
    kept, reworded, shortened, untabbed, empty, unknown, merged = workspace.add_sentences(7)
    words, labels = labeled(merged)
    llm.answers = {
        reworded: answer(*labeled(reworded)).replace("nstory", "nstories", 1),
        shortened: answer(*labeled(shortened)).removesuffix("\nO\t."),
        untabbed: answer(*labeled(untabbed)).replace("\t", " ", 1),
        empty: "",
        # A CoNLL-2000 label, but not one of the training data.
        unknown: answer(*labeled(unknown)).replace("PP\t", "INTJ\t"),
        merged: answer(words, [*labels[:3], "B-NP", "I-NP", "I-NP", "O"]),
    }

    result = workspace.label()

    assert result.exit_code == 0, result.output
    assert workspace.written() == [labeled(kept)]
    assert counts(result) == [
        "kept 1",
        "words changed 2",
        "unreadable answer 2",
        "unknown label 1",
        "differs from the rules 1",
    ]
    manifest = json.loads((workspace.output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kept"] == 1
    assert list(manifest["rejected"].values()) == [2, 2, 1, 1]


def test_labels_whole_sentences_of_5_to_60_words_once(workspace: Workspace, llm: Llm) -> None:
    shortest = make_words("a n v n .", "short")
    longest = make_words("a n v a n" + " p a n" * 18 + " .", "long")
    quoted = [
        make_words(f"a n v a n . {quote}", name) for quote, name in zip(QUOTES, ("speech", "saying"), strict=True)
    ]
    others = [make_words(f"a n v a n {end}", name) for end, name in (("!", "shout"), ("?", "query"))]
    assert [len(sentence.split()) for sentence in (shortest, longest)] == [5, 60]
    workspace.add(
        make_words("a n v a n", "heading"),
        f"{shortest} {longest}",
        make_words("a n v .", "tiny"),
        make_words("a n v n" + " p a n" * 18 + " p n .", "huge"),
        *quoted,
    )
    workspace.add(*others, shortest)

    result = workspace.label()

    assert result.exit_code == 0, result.output
    expected = [shortest, longest, *quoted, *others]
    assert sorted(llm.answered) == sorted([*VALIDATION, *expected])
    assert sorted(workspace.written()) == sorted(labeled(sentence) for sentence in expected)


def test_seed_decides_which_sentences_are_labeled(workspace: Workspace, llm: Llm) -> None:
    workspace.add_sentences(8)

    def chosen(seed: int, name: str) -> tuple[str, ...]:
        llm.answered.clear()
        result = workspace.label("--sentences", "3", "--seed", str(seed), output_dir=workspace.root / name)
        assert result.exit_code == 0, result.output
        return tuple(sorted(set(llm.answered) - set(VALIDATION)))

    selections = [chosen(seed, f"seed-{seed}") for seed in range(4)]

    assert {len(selection) for selection in selections} == {3}
    assert len(set(selections)) > 1
    assert chosen(0, "again") == selections[0]


def test_sentences_of_gum_documents_are_neither_labeled_nor_written(workspace: Workspace, llm: Llm) -> None:
    titles = {"flood": "Flood, then 'calm'", "peres": "Peres on peace", "nasa": "NASA Lands Shuttle"}
    for name, title in titles.items():
        workspace.add(make_words("a n v a n .", name), title=title)
    # A Wikipedia article, so another text than the Wikinews article of that name.
    village = make_words("a n v a n .", "village")
    workspace.add(village, title="Quiet village")
    other = make_words("a n v a n .", "other")
    workspace.add(VALIDATION[0], TEST[0], other)
    # The same words with the other kind of quotes.
    curly, straight = f"“ {make_words('a n v a n .', 'curly')} ”", f'" {make_words("a n v a n .", "straight")} "'
    write_conll([labeled(curly)], workspace.gum_dir / "validation.conll", append=True)
    write_conll([labeled(straight)], workspace.gum_dir / "test.conll", append=True)
    workspace.add(curly.replace("“", '"').replace("”", '"'), straight.replace('"', "“", 1).replace('"', "”"))

    result = workspace.label()

    assert result.exit_code == 0, result.output
    assert sorted(llm.answered) == sorted([*VALIDATION, curly, village, other])
    assert sorted(workspace.written()) == sorted([labeled(village), labeled(other)])


def test_concurrency_does_not_change_the_data(workspace: Workspace, llm: Llm) -> None:
    workspace.add_sentences(8)
    llm.delay = 0.05
    files: list[bytes] = []
    most_active: list[int] = []
    for concurrency in ("1", "4"):
        llm.most_active = 0
        output_dir = workspace.root / concurrency
        result = workspace.label("--concurrency", concurrency, output_dir=output_dir)
        assert result.exit_code == 0, result.output
        files.append((output_dir / "train.conll").read_bytes())
        most_active.append(llm.most_active)

    assert files[0] == files[1]
    assert most_active[0] == 1
    assert 1 < most_active[1] <= 4


@pytest.mark.parametrize("rejected", [2, 0], ids=["all-rejected", "no-candidates"])
def test_no_kept_sentence_is_an_error(workspace: Workspace, llm: Llm, rejected: int) -> None:
    workspace.add("no sentence")
    llm.answers = dict.fromkeys(workspace.add_sentences(rejected), "no phrases")

    result = workspace.label()

    assert_exits_with_error(result)
    assert counts(result) == [
        "kept 0",
        "words changed 0",
        f"unreadable answer {rejected}",
        "unknown label 0",
        "differs from the rules 0",
    ]
    assert sorted(llm.answered) == sorted([*VALIDATION, *llm.answers])
    assert not workspace.output_dir.exists()


# --- the check on the validation data ----------------------------------------------------------------------------


def test_low_f1_on_the_validation_data_stops_before_labeling(workspace: Workspace, llm: Llm) -> None:
    """The expected F1 values, from (correct, predicted, gold) phrases.

    NP (3, 4, 8), VP (2, 2, 4), PP (0, 0, 1), ADJP (0, 2, 0), total (5, 8, 13).
    """
    right, wrong = VALIDATION
    untabbed, reworded = (make_words("a n v a n .", name) for name in ("proof", "trial"))
    validation = [right, wrong, untabbed, reworded]
    write_conll([labeled(sentence) for sentence in validation], workspace.gum_dir / "validation.conll")
    words, labels = labeled(wrong)
    llm.answers = {
        wrong: answer(words, [*labels[:3], "B-NP", "B-ADJP", "B-ADJP", "O"]),
        untabbed: answer(*labeled(untabbed)).replace("\t", " "),
        reworded: answer(*labeled(reworded)).replace("ntrial", "ntrials", 1),
    }
    sentences = workspace.add_sentences(2)

    result = workspace.label()

    error = assert_exits_with_error(result)
    assert "47.6" in error and "80" in error
    rows = {line.split()[0]: line.split()[1:] for line in result.stdout.splitlines() if line.split()}
    for label, f1 in {"NP": "50.0", "VP": "66.7", "PP": "0.0", "ADJP": "0.0", "total": "47.6"}.items():
        assert f1 in rows.get(label, []), result.output
    assert sorted(llm.answered) == sorted(validation)
    assert not workspace.output_dir.exists()

    # A lower minimum works, and the validation sentences are not labeled again.
    result = workspace.label("--min-f1", "47")

    assert result.exit_code == 0, result.output
    assert sorted(llm.answered) == sorted([*validation, *sentences])
    assert sorted(workspace.written()) == sorted(labeled(sentence) for sentence in sentences)


def test_prompts_have_examples_of_the_training_data_only(workspace: Workspace, llm: Llm) -> None:
    workspace.add_sentences(2)

    result = workspace.label()

    assert result.exit_code == 0, result.output
    assert len(llm.prompts) == 4
    for sentence, prompt in llm.prompts:
        words = set(re.findall(r"\w+", prompt))
        held_out = {word for other in VALIDATION + TEST if other != sentence for word in re.findall(r"\w+", other)}
        assert not words & held_out
        assert words & set(" ".join(TRAIN).split())


# --- interrupted and refused runs --------------------------------------------------------------------------------


def cut_off_last_line(file: Path) -> None:
    """Leave half a line at the end of a file, as a crash while writing does."""
    last = file.read_bytes().splitlines()[-1]
    with file.open("ab") as progress:
        progress.write(last[: len(last) // 2])


def test_interrupted_run_continues_where_it_stopped(workspace: Workspace, llm: Llm) -> None:
    sentences = workspace.add_sentences(4)
    # Rejected sentences are not labeled again either.
    llm.answers = {
        sentences[0]: "no phrases",
        sentences[1]: answer(*labeled(sentences[1])).replace("PP\t", "INTJ\t"),
    }
    uninterrupted = workspace.root / "uninterrupted"
    result = workspace.label(output_dir=uninterrupted)
    assert result.exit_code == 0, result.output
    llm.answered.clear()

    # Of six sentences the first run labels one of the validation data, the second run the other one and two articles.
    for answers_left in (1, 3):
        llm.answers_left = answers_left
        assert_exits_with_error(workspace.label("--concurrency", "1"))
        assert not workspace.output_dir.exists()
        cut_off_last_line(workspace.progress_dir / "answers.jsonl")
    llm.answers_left = None
    result = workspace.label("--concurrency", "1")

    assert result.exit_code == 0, result.output
    assert Counter(llm.answered) == Counter([*VALIDATION, *sentences])
    assert not workspace.progress_dir.exists()
    for name in ("train.conll", "manifest.json"):
        assert (workspace.output_dir / name).read_bytes() == (uninterrupted / name).read_bytes()


@pytest.mark.parametrize("sentences", [2, 6])
def test_interrupted_run_continues_with_another_number_of_sentences(
    workspace: Workspace, llm: Llm, sentences: int
) -> None:
    workspace.add_sentences(8)
    uninterrupted = workspace.root / "uninterrupted"
    expected = workspace.label("--sentences", str(sentences), output_dir=uninterrupted)
    assert expected.exit_code == 0, expected.output
    llm.answered.clear()
    # Both validation sentences and three of four articles.
    llm.answers_left = 5
    assert_exits_with_error(workspace.label("--sentences", "4", "--concurrency", "1"))
    llm.answers_left = None

    result = workspace.label("--sentences", str(sentences), "--concurrency", "1")

    assert result.exit_code == 0, result.output
    assert len(llm.answered) == len(set(llm.answered)) == len(VALIDATION) + max(3, sentences)
    assert counts(result) == counts(expected)
    for name in ("train.conll", "manifest.json"):
        assert (workspace.output_dir / name).read_bytes() == (uninterrupted / name).read_bytes()


def use_other_model(_: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "agent_model", "test/other-7B")


def change_gum_data(name: str) -> Callable[[Workspace, pytest.MonkeyPatch], None]:
    def change(workspace: Workspace, _: pytest.MonkeyPatch) -> None:
        write_conll([labeled(make_words("a n v a n .", "added"))], workspace.gum_dir / name, append=True)

    return change


@pytest.mark.parametrize(
    ("change", "options"),
    [
        pytest.param(use_other_model, [], id="model"),
        pytest.param(None, ["--seed", "1"], id="seed"),
        pytest.param(None, ["--llm-license", "Other License 1.0"], id="license"),
        pytest.param(change_gum_data("train.conll"), [], id="training-data"),
        pytest.param(change_gum_data("test.conll"), [], id="test-data"),
    ],
)
def test_progress_of_another_run_is_not_continued(
    workspace: Workspace,
    llm: Llm,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Workspace, pytest.MonkeyPatch], None] | None,
    options: list[str],
) -> None:
    workspace.add_sentences(3)
    llm.answers_left = 3
    assert_exits_with_error(workspace.label())
    llm.answers_left = None
    llm.prompts.clear()
    if change:
        change(workspace, monkeypatch)

    error = assert_exits_with_error(workspace.label(*options))

    assert str(workspace.progress_dir) in error
    assert llm.prompts == []
    assert not workspace.output_dir.exists()


def test_existing_output_directory_is_left_alone(workspace: Workspace, llm: Llm) -> None:
    workspace.add_sentences(1)
    workspace.output_dir.mkdir()
    (workspace.output_dir / "train.conll").write_text("earlier data")

    error = assert_exits_with_error(workspace.label())

    assert str(workspace.output_dir) in error
    assert llm.prompts == []
    assert [path.read_text() for path in workspace.output_dir.iterdir()] == ["earlier data"]


@pytest.mark.parametrize("name", ["train.conll", "validation.conll", "test.conll", "manifest.json"])
def test_missing_gum_file_stops_the_command(workspace: Workspace, llm: Llm, name: str) -> None:
    workspace.add_sentences(1)
    (workspace.gum_dir / name).unlink()

    error = assert_exits_with_error(workspace.label())

    assert name in error
    assert llm.prompts == []
    assert not workspace.output_dir.exists()


def test_llm_that_is_not_configured_stops_the_command(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace.add_sentences(1)
    monkeypatch.setattr(config, "agent_base_url", None)

    error = assert_exits_with_error(workspace.label())

    assert "AGENT_BASE_URL" in error
    assert not workspace.output_dir.exists()


@pytest.mark.parametrize("llm_license", ["", "  "])
def test_blank_license_of_the_llm_is_refused(workspace: Workspace, llm: Llm, llm_license: str) -> None:
    workspace.add_sentences(1)

    error = assert_exits_with_error(workspace.label("--llm-license", llm_license))

    assert "license" in error.lower()
    assert llm.prompts == []
    assert list(workspace.root.iterdir()) == [workspace.gum_dir]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(None, id="closed-port"),
        pytest.param(Response(401), id="key-refused"),
        pytest.param(Response(500), id="server-error"),
        # What a wrong AGENT_BASE_URL can give.
        pytest.param(Response(200, "text/html", "<html><body>Welcome</body></html>"), id="web-page"),
        pytest.param(Response(200, body="Welcome"), id="invalid-json"),
        pytest.param(Response(200, body='{"status": "ok"}'), id="json-without-choices"),
    ],
)
def test_llm_that_cannot_be_used_stops_the_command(
    workspace: Workspace, llm: Llm, monkeypatch: pytest.MonkeyPatch, failure: Response | None
) -> None:
    sentences = workspace.add_sentences(1)
    address = config.agent_base_url
    if failure is None:
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            port = unused.getsockname()[1]
        monkeypatch.setattr(config, "agent_base_url", f"http://127.0.0.1:{port}/v1")
    else:
        llm.answers_left, llm.failure = 0, failure

    result = workspace.label()

    error = assert_exits_with_error(result)
    assert "LLM" in error and "F1" not in error
    assert API_KEY not in result.output
    assert not workspace.output_dir.exists()

    # Nothing was saved as an answer, so the same command works once the server does.
    monkeypatch.setattr(config, "agent_base_url", address)
    llm.answers_left = None
    result = workspace.label()

    assert result.exit_code == 0, result.output
    assert sorted(llm.answered) == sorted([*VALIDATION, *sentences])
    assert workspace.written() == [labeled(sentence) for sentence in sentences]
