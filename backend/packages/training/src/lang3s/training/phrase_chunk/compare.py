"""Show what changes when one phrase chunker replaces another.

Run ``python -m lang3s.training phrase-chunk-compare ADAPTER_A ADAPTER_B --data-dir DIR --coref-dataset FILE --text
FILE``. It prints the phrase scores on the test data, the coreference scores with each adapter and without one, and the
extracted events that differ. It only reads.
"""

import json
import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from itertools import zip_longest
from pathlib import Path
from typing import NamedTuple

import click

from lang3s.core import config
from lang3s.core.extra.itertools import batch_iterable
from lang3s.nlp.embedding import Embedder
from lang3s.nlp.pipeline.core import annotate_parsed, pre_coref_steps
from lang3s.nlp.pipeline.event import event_extraction_step
from lang3s.nlp.pipeline.heavy_tagger.multi_task_transformer import MultiTaskTransformer
from lang3s.nlp.pipeline.heavy_tagger.task import Task, bio_to_spans, repair_bio_seq
from lang3s.nlp.pipeline.spacy import core_nlp
from lang3s.nlp.schema import AnnotationTypes, Document, Metadata
from lang3s.training.coref.coref_benchmark import ANNOTATION_BATCH_SIZE, BASELINE_PROFILE
from lang3s.training.coref.eval.benchmark import PROFILES, load_dataset, run_profiles
from lang3s.training.embedding.compare import print_table
from lang3s.training.event.dataset import LabeledSentence, read_conll

logger = logging.getLogger(__name__)

NAME = "phrase_chunk"
MAX_EXAMPLES = 10


def read_input[T](read: Callable[[Path], T], path: Path) -> T:
    try:
        return read(path)
    except click.ClickException:
        raise
    except Exception as error:
        logger.exception("Could not read %s", path)
        raise click.ClickException(f"Could not read {path}: {type(error).__name__}") from error


# --- adapters ----------------------------------------------------------------------------------------------------


def load_adapter(directory: Path) -> Task:
    task = Task.model_validate(json.loads((directory / f"{NAME}.config.json").read_text(encoding="utf-8")))
    if task.name != NAME:
        raise click.ClickException(f"The adapter in {directory} is named {task.name}, not {NAME}")
    if task.language not in (None, "en"):
        raise click.ClickException(f"The adapter in {directory} is for the language {task.language}, not en")
    task.load_model_head(path=directory, device=config.tagger_inference_device)
    return task


def use_adapter(adapter: Task | None) -> None:
    """Make the heavy tagger find phrases with ``adapter``, or not at all, in place of the installed adapter."""
    registry = MultiTaskTransformer().registry
    registry.registry.pop(NAME, None)
    if adapter:
        registry.register_task(adapter)


# --- phrases -----------------------------------------------------------------------------------------------------

type Phrase = tuple[int, str, int, int]
"""The index of the sentence, the label, and the first and the end word."""


def collect_phrases(sentences: Sequence[Sequence[tuple[str, int, int]]]) -> set[Phrase]:
    return {(index, *span) for index, spans in enumerate(sentences) for span in spans}


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}" if whole else "-"


def _score_cells(expected: set[Phrase], found: set[Phrase]) -> list[str]:
    """Precision, recall and F1. Only phrases with the right first word, last word and label are correct."""
    correct = len(expected & found)
    return [
        _percent(correct, len(found)),
        _percent(correct, len(expected)),
        _percent(2 * correct, len(found) + len(expected)),
    ]


def compare_phrases(adapters: Sequence[Task], sentences: Sequence[LabeledSentence]) -> None:
    embedding = Embedder()([words for words, _ in sentences], is_split_into_words=True)
    expected = collect_phrases([bio_to_spans(repair_bio_seq(labels)) for _, labels in sentences])
    found: list[set[Phrase]] = []
    for adapter in adapters:
        use_adapter(adapter)
        output = MultiTaskTransformer().forward(embedding, tasks=[NAME], language="en")[NAME]
        found.append(collect_phrases(output.labels))  # type: ignore[arg-type]

    labels = {phrase[1] for phrase in expected}
    labels |= {label[2:] for adapter in adapters for label in adapter.label2id if label != "O"}
    rows: dict[str, list[str]] = {}
    for label in sorted(labels):
        of_label = [{phrase for phrase in phrases if phrase[1] == label} for phrases in (expected, *found)]
        rows[label] = [cell for phrases in of_label[1:] for cell in _score_cells(of_label[0], phrases)]
    rows["total"] = [cell for phrases in found for cell in _score_cells(expected, phrases)]
    click.echo(f"Phrases in {len(sentences)} test sentences (precision, recall and F1 in percent):")
    print_table(("A P", "A R", "A F1", "B P", "B R", "B F1"), rows)


# --- coreference -------------------------------------------------------------------------------------------------


def coref_score(adapter: Task | None, dataset: Path) -> tuple[float, int]:
    """The CoNLL F1 and the number of documents."""
    use_adapter(adapter)
    # Loaded for every run, because the steps add their annotations to the documents.
    documents = read_input(load_dataset, dataset)
    for batch in batch_iterable((document.document for document in documents), ANNOTATION_BATCH_SIZE):
        annotate_parsed(batch, pre_coref_steps())
    run = run_profiles(documents, {BASELINE_PROFILE: PROFILES[BASELINE_PROFILE]})[BASELINE_PROFILE]
    return run.evaluation.metrics.conll_f1, len(documents)


def compare_coref(adapters: Sequence[Task], dataset: Path) -> None:
    scores = [coref_score(adapter, dataset) for adapter in (*adapters, None)]
    click.echo(f"\nCoreference in {scores[0][1]} documents (CoNLL F1 in percent, profile {BASELINE_PROFILE}):")
    rows = {name: [f"{100 * f1:.2f}"] for name, (f1, _) in zip(("A", "B", "none"), scores, strict=True)}
    print_table(("CoNLL F1",), rows)


# --- events ------------------------------------------------------------------------------------------------------


class Event(NamedTuple):
    type: str
    trigger: str
    agent: str | None
    patient: str | None
    complement: str | None
    time: str | None
    location: str | None
    sentence: str


type Place = tuple[int, int]
"""The first and the end token of the trigger."""


def extract_events(adapter: Task, text: str) -> dict[Place, Counter[Event]]:
    use_adapter(adapter)
    document = Document.create_text_document(
        document_id="text", document_title="text", document_metadata={"language": "en"}, text_content=text
    )
    core_nlp("en", [document])
    annotate_parsed([document], [*pre_coref_steps(), event_extraction_step])
    # Several events can have the same trigger.
    events: dict[Place, Counter[Event]] = defaultdict(Counter)
    for annotation in document.text.annotations_of_type(AnnotationTypes.EVENT):
        event = Event(
            annotation.value,
            annotation.content,
            annotation.get(Metadata.AGENT_TEXT),
            annotation.get(Metadata.PATIENT_TEXT),
            annotation.get(Metadata.COMPLEMENT_TEXT),
            annotation.get(Metadata.TIME_TEXT),
            annotation.get(Metadata.LOCATION_TEXT),
            annotation.sentence.content,
        )
        events[annotation.start, annotation.end][event] += 1
    return events


def _format_event(event: Event | None) -> str:
    if event is None:
        return "no event"
    values = event._asdict()
    del values["sentence"]
    return ", ".join(f"{name}={value!r}" for name, value in values.items() if value)


def compare_events(adapters: Sequence[Task], text: str) -> None:
    by_a, by_b = (extract_events(adapter, text) for adapter in adapters)
    pairs: list[tuple[Event | None, Event | None]] = []
    for place in sorted(by_a.keys() | by_b.keys()):
        events_a, events_b = by_a.get(place, Counter()), by_b.get(place, Counter())
        # What is left at the same place is one event with other values.
        pairs += zip_longest((events_a - events_b).elements(), (events_b - events_a).elements())

    click.echo("\nEvents in the text:")
    for name, events in (("A", by_a), ("B", by_b)):
        click.echo(f"found with {name}: {sum(counter.total() for counter in events.values())}")
    click.echo(f"different: {len(pairs)}")
    if pairs:
        click.echo(f"\nFirst {min(len(pairs), MAX_EXAMPLES)} events that differ:")
    for event_a, event_b in pairs[:MAX_EXAMPLES]:
        event = event_a or event_b
        assert event is not None
        click.echo(" ".join(event.sentence.split()))
        click.echo(f"  A: {_format_event(event_a)}")
        click.echo(f"  B: {_format_event(event_b)}")


# --- command -----------------------------------------------------------------------------------------------------


@click.command("phrase-chunk-compare")
@click.argument("adapter_a", type=click.Path(path_type=Path))
@click.argument("adapter_b", type=click.Path(path_type=Path))
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory written by phrase-chunk-build-data. Only its test.conll is read.",
)
@click.option(
    "--coref-dataset",
    type=click.Path(path_type=Path),
    required=True,
    help="Benchmark JSON file or CoNLL-2012 file, as for coref-eval.",
)
@click.option("--text", type=click.Path(path_type=Path), required=True, help="English UTF-8 text to find events in.")
def phrase_chunk_compare_cli(
    adapter_a: Path, adapter_b: Path, data_dir: Path, coref_dataset: Path, text: Path
) -> None:
    """Compare the phrase chunkers in the directories ADAPTER_A and ADAPTER_B."""
    directories = (adapter_a, adapter_b)
    test_file = data_dir / "test.conll"
    adapter_files = [path / name for path in directories for name in (f"{NAME}_head.pt", f"{NAME}.config.json")]
    for path in (*adapter_files, test_file, coref_dataset, text):
        if not path.is_file():
            raise click.ClickException(f"Missing file: {path}")
    adapters = [read_input(load_adapter, directory) for directory in directories]
    sentences = read_input(read_conll, test_file)
    if not sentences:
        raise click.ClickException(f"There are no sentences in {test_file}")
    content = read_input(lambda path: path.read_text(encoding="utf-8"), text)
    try:
        compare_phrases(adapters, sentences)
        compare_coref(adapters, coref_dataset)
        compare_events(adapters, content)
    except click.ClickException:
        raise
    except Exception as error:
        logger.exception("Comparing the phrase chunkers failed")
        raise click.ClickException(f"Could not compare the adapters: {type(error).__name__}") from error
    click.echo(f"\nA: {adapter_a}\nB: {adapter_b}")
