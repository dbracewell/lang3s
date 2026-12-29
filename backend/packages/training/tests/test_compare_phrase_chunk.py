"""Story 200: ``phrase-chunk-compare`` shows what changes when one phrase chunker replaces another.

Everything runs offline on the CPU through the ``lang3s.training`` CLI. The adapters are real heads on the tiny
embedding model of ``use_tiny_models``, fitted until each word gets the label of a fixed table, so every expected value
follows from the tables. Parsing, NER, coreference and event extraction are replaced on the ``compare`` module.
"""

import importlib
import json
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import torch
from click.testing import CliRunner, Result

from lang3s.nlp.embedding import Embedder
from lang3s.nlp.pipeline.heavy_tagger import heavy_tagger_step
from lang3s.nlp.pipeline.heavy_tagger.task import Task
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.training.__main__ import cli
from lang3s.training.coref.eval.benchmark import BenchmarkDocument, ProfileRun
from lang3s.training.coref.eval.conll_metrics import CorefMetrics, Score
from lang3s.training.coref.eval.coref_eval import CorpusEvaluation, GoldCluster
from lang3s.training.event.dataset import write_conll

type UseTinyModels = Callable[[pytest.MonkeyPatch, Path], None]
type Parse = Callable[[str, list[Any]], None]
type Span = tuple[int, int, str]

# The label each adapter gives a word; other words get "O".
SHARED = {"the": "B-NP", "dog": "B-NP", "hen": "B-NP", "saw": "B-VP", "ran": "B-VP"}
ADAPTER_A = SHARED | {"cat": "I-NP", "up": "I-VP", "off": "B-UCP"}
ADAPTER_B = SHARED | {"cat": "B-NP", "up": "B-PP", "off": "B-PRT"}
# Installed in the storage root. The installed phrase chunker is neither A nor B and must never be used.
INSTALLED = {word: "B-LST" for word in ADAPTER_A}
EVENT_TRIGGERS = {"saw": "B-Perceive", "ran": "B-Move"}

TEST_SENTENCES = [
    ("the cat saw dog", "B-NP I-NP B-VP B-NP"),
    ("dog ran off .", "B-NP B-VP B-PRT O"),
    ("ran up the cat .", "B-VP B-PP B-NP I-NP O"),
    ("saw up", "B-VP B-PRT"),
]
# Precision, recall and F1 of A and then of B, counted by hand from the correct, predicted and expected phrases.
EXPECTED_SCORES = {
    "NP": [4 / 4, 4 / 4, 1, 2 / 6, 2 / 4, 0.4],
    "VP": [2 / 4, 2 / 4, 0.5, 4 / 4, 4 / 4, 1],
    # A knows this label but never predicts it.
    "PRT": [0, 0, 0, 1 / 1, 1 / 2, 2 / 3],
    "PP": [0, 0, 0, 1 / 2, 1 / 1, 2 / 3],
    # Only A knows this label, and the test file does not have it.
    "UCP": [0, 0, 0, 0, 0, 0],
    "total": [6 / 9, 6 / 11, 0.6, 8 / 13, 8 / 11, 2 / 3],
}

COREF_TEXTS = ["the cat saw dog . dog ran off .", "ran up the cat ."]
COREF_CHUNKS: dict[str, list[list[Span]]] = {
    "A": [
        [(0, 2, "NP"), (2, 3, "VP"), (3, 4, "NP"), (5, 6, "NP"), (6, 7, "VP"), (7, 8, "UCP")],
        [(0, 2, "VP"), (2, 4, "NP")],
    ],
    "B": [
        [(0, 1, "NP"), (1, 2, "NP"), (2, 3, "VP"), (3, 4, "NP"), (5, 6, "NP"), (6, 7, "VP"), (7, 8, "PRT")],
        [(0, 1, "VP"), (1, 2, "PP"), (2, 3, "NP"), (3, 4, "NP")],
    ],
    "none": [[], []],
}
COREF_TRIGGERS: list[list[Span]] = [[(2, 3, "Perceive"), (6, 7, "Move")], [(0, 1, "Move")]]
COREF_SCORES = {"A": 0.7341, "B": 0.4127, "none": 0.1893}

# The value of an event that depends on the adapter in a sentence with this word.
VARYING_FIELDS: dict[str, Metadata | None] = {
    "gin": None,  # the event type
    "jam": Metadata.AGENT_TEXT,
    "kit": Metadata.PATIENT_TEXT,
    "lid": Metadata.COMPLEMENT_TEXT,
    "mud": Metadata.TIME_TEXT,
    "nut": Metadata.LOCATION_TEXT,
}
SAME_EVENTS = 11
# One event for each varying field, and one that only B finds.
TEXT = "\n".join(
    [f"the cat saw dog {word} ." for word in VARYING_FIELDS] + ["hen ran off ."] * SAME_EVENTS + ["ran up the cat ."]
)
# Several events with one trigger: two that are the same, one that only B finds, and two that vary.
SHARED_TRIGGER = "hen hen ran up the cat jam kit ."


def spans(document: Any, annotation_type: str) -> list[Span]:
    return sorted((a.start, a.end, a.value) for a in document.text.annotations_of_type(annotation_type))


def save_adapter(directory: Path, name: str, labels: Mapping[str, str], extra_labels: Sequence[str] = ()) -> None:
    """Fit a head that gives every word its label from ``labels`` and save it as the ``name`` adapter."""
    kinds = sorted({label[2:] for label in labels.values()} | set(extra_labels))
    label2id = {label: i for i, label in enumerate(["O", *(f"{prefix}-{kind}" for kind in kinds for prefix in "BI")])}
    coref_sentences = " ".join(COREF_TEXTS).replace(" . ", " .\n").splitlines()
    texts = [text for text, _ in TEST_SENTENCES] + coref_sentences + [*TEXT.splitlines(), SHARED_TRIGGER]
    sentences = [text.split() for text in dict.fromkeys(texts)]
    embedding = Embedder()(sentences, is_split_into_words=True)
    hidden, mask = map(torch.from_numpy, embedding.padded_token_embeddings_with_mask())
    gold = torch.full(mask.shape, -100)
    for row, (words, mapping) in enumerate(zip(sentences, embedding.mapping, strict=True)):
        for word_id, word in enumerate(words):
            gold[row, mapping.word_ids.index(word_id)] = label2id[labels.get(word, "O")]

    params = {"dora_rank": 4, "lora_rank": 4, "dropout": 0.0}
    task = Task.model_validate(
        {
            "name": name,
            "type": "token",
            "annotation_type": name,
            "label2id": label2id,
            "language": "en",
            "params": params,
        }
    )
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(0)
        head = task.load_model_head(path=None)
        optimizer = torch.optim.Adam(head.parameters(), lr=1e-3)
        for _ in range(300):
            logits, loss = head(hidden=hidden.float(), mask=mask.bool(), labels=gold, return_logits=True)
            if loss.item() < 0.01 and bool((logits.argmax(-1) == gold)[gold != -100].all()):
                break
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        else:
            raise AssertionError(f"The {name} head did not learn its labels")
    directory.mkdir(parents=True)
    torch.save(head.state_dict(), directory / f"{name}_head.pt")
    (directory / f"{name}.config.json").write_text(json.dumps(task.model_dump(mode="json")), encoding="utf-8")


class Files(NamedTuple):
    root_dir: Path
    adapter_a: Path
    adapter_b: Path
    data_dir: Path
    coref_dataset: Path
    text: Path


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory, use_tiny_models: UseTinyModels) -> Files:
    base = tmp_path_factory.mktemp("compare")
    files = Files(
        base / "root", base / "current", base / "new chunker", base / "data", base / "coref.json", base / "text.txt"
    )
    with pytest.MonkeyPatch.context() as monkeypatch:
        use_tiny_models(monkeypatch, files.root_dir)
        save_adapter(files.adapter_a, "phrase_chunk", ADAPTER_A, extra_labels=["PP", "PRT"])
        save_adapter(files.adapter_b, "phrase_chunk", ADAPTER_B)
        adapters_dir = files.root_dir / "models" / "adapters"
        save_adapter(adapters_dir / "phrase_chunk", "phrase_chunk", INSTALLED)
        save_adapter(adapters_dir / "event_trigger", "event_trigger", EVENT_TRIGGERS)
    write_conll([(words.split(), labels.split()) for words, labels in TEST_SENTENCES], files.data_dir / "test.conll")
    files.coref_dataset.write_text("{}", encoding="utf-8")
    files.text.write_text(TEXT, encoding="utf-8")
    return files


class Scored(NamedTuple):
    """The annotations of the documents in one coreference run."""

    chunks: list[list[Span]]
    triggers: list[list[Span]]
    entities: list[int]


class Comparison(NamedTuple):
    result: Result
    output: str
    scored: list[Scored]


def extract_events(documents: list[Any], tasks: Any = None) -> None:
    """Stands in for ``event_extraction_step``: some words give an event, which can depend on the phrase chunks."""
    for document in (pipeline_document.document for pipeline_document in documents):
        chunks = document.text.annotations_of_type(AnnotationTypes.PHRASE_CHUNK)
        for sentence in document.text.sentences:
            words = [token.content for token in sentence.tokens]
            inside = {
                (chunk.content, chunk.value)
                for chunk in chunks
                if sentence.start <= chunk.start and chunk.end <= sentence.end
            }
            trigger = next(token for token in sentence.tokens if token.content in EVENT_TRIGGERS)
            for word in words:
                event_type, values = "Perceive", {Metadata.AGENT_TEXT: "someone"}
                if word == "hen":
                    values = {Metadata.AGENT_TEXT: "hen"}
                elif word == "up" and ("up", "PP") in inside:
                    values = {Metadata.AGENT_TEXT: "agent-of-b-only"}
                elif word in VARYING_FIELDS:
                    value = f"{word}-{'one' if ('the cat', 'NP') in inside else 'two'}"
                    field = VARYING_FIELDS[word]
                    if field is None:
                        event_type = value
                    else:
                        values[field] = value
                else:
                    continue
                event = document.text.add_annotation(
                    content=trigger.content,
                    start=trigger.start,
                    end=trigger.end,
                    sentence_index=sentence.sentence_index,
                    type_=AnnotationTypes.EVENT,
                    value=event_type,
                    source="event",
                )
                for field, value in values.items():
                    event[field] = value


def compare(
    files: Files,
    adapter_a: Path,
    adapter_b: Path,
    use_tiny_models: UseTinyModels,
    whitespace_nlp: Parse,
) -> Comparison:
    module = importlib.import_module("lang3s.training.phrase_chunk.compare")
    scored: list[Scored] = []

    def load_dataset(path: str | Path) -> list[BenchmarkDocument]:
        assert Path(path) == files.coref_dataset
        documents = [
            Document.create_text_document(
                document_id=f"coref-{index}",
                document_title=f"coref-{index}",
                document_metadata={"language": "en"},
                text_content=text,
            )
            for index, text in enumerate(COREF_TEXTS)
        ]
        whitespace_nlp("en", documents)
        return [
            BenchmarkDocument(document=document, clusters=[GoldCluster(((0, 1), (3, 4)))], name=document.id)
            for document in documents
        ]

    def find_entities(documents: list[Any], tasks: Any = None) -> None:
        """Stands in for NER."""
        for document in (pipeline_document.document for pipeline_document in documents):
            document.text.add_annotation(
                content=document.text.tokens[0].content,
                start=0,
                end=1,
                sentence_index=0,
                type_=AnnotationTypes.ENTITY,
                value="ORG",
                source="ner",
            )

    def run_profiles(docs: Any, profiles: Mapping[str, Any], *, neural_backend: Any = None) -> dict[str, ProfileRun]:
        """The score depends only on whose phrase chunks the documents have."""
        assert {name: set(stages) for name, stages in profiles.items()} == {"sieve+hobbs": {"sieve", "hobbs"}}
        assert neural_backend is None
        documents = [doc.document for doc in docs]
        chunks = [spans(document, AnnotationTypes.PHRASE_CHUNK) for document in documents]
        scored.append(
            Scored(
                chunks,
                [spans(document, "event_trigger") for document in documents],
                [len(document.text.annotations_of_type(AnnotationTypes.ENTITY)) for document in documents],
            )
        )
        value = next((COREF_SCORES[name] for name, expected in COREF_CHUNKS.items() if chunks == expected), 0.0)
        score = Score(value, 1, value, 1)
        evaluation = CorpusEvaluation(documents=[], metrics=CorefMetrics(score, score, score), by_phenomenon={})
        return {name: ProfileRun(name=name, documents=documents, evaluation=evaluation) for name in profiles}

    options = {"--data-dir": files.data_dir, "--coref-dataset": files.coref_dataset, "--text": files.text}
    with pytest.MonkeyPatch.context() as monkeypatch:
        use_tiny_models(monkeypatch, files.root_dir)
        monkeypatch.chdir(files.root_dir.parent)
        monkeypatch.setattr(module, "core_nlp", whitespace_nlp)
        monkeypatch.setattr(module, "pre_coref_steps", lambda: [heavy_tagger_step, find_entities])
        monkeypatch.setattr(module, "event_extraction_step", extract_events)
        monkeypatch.setattr(module, "load_dataset", load_dataset)
        monkeypatch.setattr(module, "run_profiles", run_profiles)
        arguments = [str(value) for option in options.items() for value in option]
        result = CliRunner().invoke(cli, ["phrase-chunk-compare", str(adapter_a), str(adapter_b), *arguments])
    return Comparison(result, result.stdout, scored)


def read_files(directory: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() if path.is_file() else b"" for path in directory.rglob("*")}


@pytest.fixture(scope="module")
def comparison(files: Files, use_tiny_models: UseTinyModels, whitespace_nlp: Parse) -> Comparison:
    before = read_files(files.root_dir.parent)

    comparison = compare(files, files.adapter_a, files.adapter_b, use_tiny_models, whitespace_nlp)

    assert comparison.result.exit_code == 0, comparison.result.output
    assert read_files(files.root_dir.parent) == before, "comparing wrote or changed a file"
    return comparison


def score_cells(row: str) -> list[float]:
    """The cells after the label as fractions, printed as fractions or percentages. A dash counts as 0."""
    cells = [cell.rstrip("%") for cell in row.split()[1:]]
    values = [0.0 if cell in ("-", "–", "—") else float(cell) for cell in cells if cell != "|"]
    return values if max(values, default=0) <= 1 else [value / 100 for value in values]


@pytest.mark.parametrize("label", EXPECTED_SCORES)
def test_scores_every_label_of_both_adapters(comparison: Comparison, label: str) -> None:
    row = next(line for line in comparison.output.splitlines() if re.match(rf"(?i)\W*{label}\b", line))

    assert score_cells(row) == pytest.approx(EXPECTED_SCORES[label], abs=0.0006), row


def test_scores_coreference_with_each_adapter_and_without_one(comparison: Comparison) -> None:
    runs = {
        name: [scored for scored in comparison.scored if scored.chunks == chunks]
        for name, chunks in COREF_CHUNKS.items()
    }
    # Every run has the documents' other annotations exactly once.
    expected = {name: [Scored(chunks, COREF_TRIGGERS, [1, 1])] for name, chunks in COREF_CHUNKS.items()}
    assert runs == expected, comparison.scored
    assert len(comparison.scored) == len(expected)

    printed = [
        name
        for value in re.findall(r"\d+\.\d+", comparison.output)
        for name, score in COREF_SCORES.items()
        if any(abs(float(value) / scale - score) <= 0.0006 for scale in (1, 100))
    ]
    assert list(dict.fromkeys(printed)) == ["A", "B", "none"], comparison.output


class EventCounts(NamedTuple):
    found_by_a: int
    found_by_b: int
    different: int


def event_counts(output: str) -> EventCounts:
    """The counts on the lines that start with "found" and "differ". Paths and examples have numbers too."""
    found = dict(re.findall(r"(?im)^\W*found\b.*\b([AB])\b\D*(\d+)$", output))
    (different,) = re.findall(r"(?im)^\W*differ\w*\D*(\d+)$", output)
    return EventCounts(int(found["A"]), int(found["B"]), int(different))


def test_shows_the_events_that_differ(comparison: Comparison) -> None:
    varying = len(VARYING_FIELDS)
    # An event that both adapters find with different values counts once.
    expected = EventCounts(varying + SAME_EVENTS, varying + SAME_EVENTS + 1, varying + 1)
    assert event_counts(comparison.output) == expected, comparison.output

    for word in VARYING_FIELDS:
        assert f"{word}-one" in comparison.output
        assert f"{word}-two" in comparison.output
    assert "agent-of-b-only" in comparison.output
    assert not re.search(r"\bhen\b", comparison.output), "an event that is the same was shown"


def test_shows_ten_of_many_differing_events(
    files: Files, tmp_path: Path, use_tiny_models: UseTinyModels, whitespace_nlp: Parse
) -> None:
    text = tmp_path / "text.txt"
    text.write_text("the cat saw dog jam .\n" * 12, encoding="utf-8")

    comparison = compare(files._replace(text=text), files.adapter_a, files.adapter_b, use_tiny_models, whitespace_nlp)

    assert comparison.result.exit_code == 0, comparison.result.output
    assert event_counts(comparison.output) == EventCounts(12, 12, 12)
    assert [comparison.output.count(value) for value in ("jam-one", "jam-two")] == [10, 10]


def test_pairs_the_events_that_share_a_trigger(
    files: Files, tmp_path: Path, use_tiny_models: UseTinyModels, whitespace_nlp: Parse
) -> None:
    text = tmp_path / "text.txt"
    text.write_text(SHARED_TRIGGER, encoding="utf-8")

    comparison = compare(files._replace(text=text), files.adapter_a, files.adapter_b, use_tiny_models, whitespace_nlp)

    assert comparison.result.exit_code == 0, comparison.result.output
    assert event_counts(comparison.output) == EventCounts(4, 5, 3)
    values = ("jam-one", "jam-two", "kit-one", "kit-two", "agent-of-b-only")
    assert [comparison.output.count(value) for value in values] == [1] * len(values), comparison.output


def change_config(directory: Path, **changes: Any) -> None:
    file = directory / "phrase_chunk.config.json"
    file.write_text(json.dumps(json.loads(file.read_text(encoding="utf-8")) | changes), encoding="utf-8")


def test_equal_adapters_have_no_differing_events(
    files: Files, tmp_path: Path, use_tiny_models: UseTinyModels, whitespace_nlp: Parse
) -> None:
    copy = shutil.copytree(files.adapter_a, tmp_path / "copy")
    # An adapter for every language works on English too.
    change_config(copy, language=None)

    comparison = compare(files, files.adapter_a, copy, use_tiny_models, whitespace_nlp)

    assert comparison.result.exit_code == 0, comparison.result.output
    assert event_counts(comparison.output).different == 0, comparison.output
    assert not re.search(r"\w+-(one|two)\b", comparison.output)


def error_line(result: Result) -> str:
    """The message of a clean exit: one line, without a traceback."""
    assert result.exit_code == 1, result.output
    # CliRunner also reports exit code 1 for an uncaught exception, which would be a traceback for the user.
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert "Traceback" not in result.output
    last = result.stderr.splitlines()[-1]
    assert last.startswith("Error: "), result.stderr
    return last


@pytest.mark.parametrize("missing", ["phrase_chunk_head.pt", "phrase_chunk.config.json"])
@pytest.mark.parametrize("position", [0, 1])
def test_directory_without_an_adapter_is_named(
    files: Files, tmp_path: Path, use_tiny_models: UseTinyModels, whitespace_nlp: Parse, missing: str, position: int
) -> None:
    broken = shutil.copytree(files.adapter_b, tmp_path / "broken")
    (broken / missing).unlink()
    adapter_a, adapter_b = (broken, files.adapter_a) if position == 0 else (files.adapter_a, broken)

    result = compare(files, adapter_a, adapter_b, use_tiny_models, whitespace_nlp).result

    assert str(broken) in error_line(result)


@pytest.mark.parametrize(
    "changes", [{"language": "de"}, {"name": "noun_chunk"}], ids=lambda changes: next(iter(changes))
)
def test_adapter_for_another_language_or_task_is_refused(
    files: Files,
    tmp_path: Path,
    use_tiny_models: UseTinyModels,
    whitespace_nlp: Parse,
    changes: dict[str, str],
) -> None:
    other = shutil.copytree(files.adapter_b, tmp_path / "other")
    change_config(other, **changes)

    message = error_line(compare(files, files.adapter_a, other, use_tiny_models, whitespace_nlp).result)

    assert str(other) in message
    (value,) = changes.values()
    assert re.search(rf"\b{value}\b", message.replace(str(other), "")), message


def test_empty_test_file_is_refused(
    files: Files, tmp_path: Path, use_tiny_models: UseTinyModels, whitespace_nlp: Parse
) -> None:
    test_file = tmp_path / "test.conll"
    test_file.write_text("\n", encoding="utf-8")

    result = compare(
        files._replace(data_dir=tmp_path), files.adapter_a, files.adapter_b, use_tiny_models, whitespace_nlp
    ).result

    assert str(test_file) in error_line(result)
