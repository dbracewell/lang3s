"""Label English Wikinews sentences with the configured LLM, as more training data for the phrase chunker.

Run ``python -m lang3s.training phrase-chunk-label-data --gum-data-dir DIR --output-dir DIR --llm-license TEXT``. The
LLM first labels the GUM validation sentences, and the command stops if it does that badly. A Wikinews sentence is kept
only if the labels of the LLM are those of the rules in ``parse_rules``. The output directory holds ``train.conll`` and
``manifest.json``, and appears only when all sentences are labeled. Until then every answer of the LLM is in
``.NAME.partial`` beside it, so that the same command continues an interrupted run.
"""

import asyncio
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import islice
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote, urlsplit

import click
from spacy.language import Language

from lang3s.core import config
from lang3s.core.normalizers import normalize_text
from lang3s.nlp.pipeline.spacy import CoreLanguageProcessor
from lang3s.training.coref.build_wikinews_coref import DATASET_NAME, DATASET_REVISION, DUMP_DATE, LICENSE
from lang3s.training.event.dataset import LabeledSentence, read_conll, write_conll
from lang3s.training.phrase_chunk.parse_rules import label_sentence

WIKINEWS_HOST = "en.wikinews.org"
SOURCE = f"English Wikinews (https://{WIKINEWS_HOST}/), dump of {DUMP_DATE}"
GUM_FILES = ("train.conll", "validation.conll", "test.conll", "manifest.json")

MIN_WORDS, MAX_WORDS = 5, 60
SENTENCE_ENDS = frozenset({".", "!", "?", '"', "”", "'", "’"})

WORDS_CHANGED = "words changed"
UNREADABLE = "unreadable answer"
UNKNOWN_LABEL = "unknown label"
DIFFERS = "differs from the rules"
REJECTIONS = (WORDS_CHANGED, UNREADABLE, UNKNOWN_LABEL, DIFFERS)

# A local server can take minutes to load the model for the first request.
REQUEST_TIMEOUT_SECONDS = 600
# Far more than the answer for a long sentence. It stops a model that repeats itself without end.
MAX_ANSWER_TOKENS = 4096
PROGRESS_STEP = 100


def stable_hash(*values: object) -> str:
    """Unlike ``hash``, the same in every run."""
    return hashlib.sha256("\t".join(map(str, values)).encode()).hexdigest()


# --- GUM ---------------------------------------------------------------------------------------------------------


class GumData(NamedTuple):
    train: list[LabeledSentence]
    validation: list[LabeledSentence]
    held_out: set[str]
    """The keys of the validation and test sentences."""
    wikinews_titles: set[str]
    checksums: dict[str, str]


def sentence_key(words: Sequence[str]) -> str:
    """The same for sentences that differ only in the kind of quotes or in where words are split."""
    return normalize_text("".join(words), unescape_html=False)


def title_key(title: str) -> str:
    return normalize_text(title.replace("_", " ")).casefold()


def load_gum(directory: Path) -> GumData:
    paths = [directory / name for name in GUM_FILES]
    for path in paths:
        if not path.is_file():
            raise click.ClickException(f"Missing data file: {path}")
    train, validation, test = (read_conll(path) for path in paths[:3])
    if not train or not validation:
        raise click.ClickException(f"There are no training or no validation sentences in {directory}")
    try:
        documents = json.loads(paths[3].read_text(encoding="utf-8"))["documents"]
        addresses = [urlsplit(document["source"]) for document in documents]
    except (ValueError, KeyError, TypeError) as error:
        raise click.ClickException(f"{paths[3]} is not a manifest of phrase-chunk-build-data") from error
    return GumData(
        train,
        validation,
        {sentence_key(words) for words, _ in validation + test},
        {
            title_key(unquote(address.path.removeprefix("/wiki/")))
            for address in addresses
            if address.hostname == WIKINEWS_HOST
        },
        {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths},
    )


# --- Wikinews ----------------------------------------------------------------------------------------------------


def load_articles(seed: int, skipped_titles: set[str]) -> Iterator[str]:
    """Yield the texts of the articles in the order that ``seed`` decides."""
    from datasets import load_dataset

    # Not streamed, because the order needs all titles, and because a stream can keep the process from ending.
    articles = load_dataset(DATASET_NAME, revision=DATASET_REVISION, split="train")
    names = zip(articles["title"], articles["url"], strict=True)
    order = sorted((stable_hash(seed, title, url), index) for index, (title, url) in enumerate(names))
    seen = set(skipped_titles)
    for _, index in order:
        article = articles[index]
        # An article is in the data once more for every address that redirects to it.
        title = title_key(article["title"])
        if title not in seen:
            seen.add(title)
            yield article["text"]


def load_parser() -> Language:
    try:
        return CoreLanguageProcessor().get_pipeline("en")
    except RuntimeError as error:
        # The message has the command that installs the model.
        raise click.ClickException(str(error)) from error


def find_candidates(texts: Iterator[str], nlp: Language, held_out: set[str]) -> Iterator[LabeledSentence]:
    """Yield the usable sentences, each once, with the labels of the rules."""
    seen = set(held_out)
    for text in texts:
        for line in text.splitlines():
            # Quotes keep their form, as in GUM, so this is not ``normalize_text``.
            for sentence in nlp(" ".join(line.split())).sents:
                words = [token.text for token in sentence]
                if not MIN_WORDS <= len(words) <= MAX_WORDS or words[-1] not in SENTENCE_ENDS:
                    continue
                # A word with a space or an invisible character cannot be compared with the answer of the LLM.
                if any(not word.isprintable() or " " in word for word in words):
                    continue
                key = sentence_key(words)
                if key not in seen:
                    seen.add(key)
                    yield words, label_sentence(sentence)


# --- prompt and answer -------------------------------------------------------------------------------------------

EXAMPLE_WORDS = range(8, 26)
# On 120 GUM training sentences, Qwen3.8-27B had an F1 of 78.2 with 12 examples, 84.7 with 40 and 85.1 with 80.
MIN_EXAMPLES = 40

INSTRUCTIONS = """\
Split an English sentence into phrases with the conventions of the CoNLL-2000 chunking task.

Write one line for each phrase, in the order of the sentence: the label, a tab, and the words of the phrase. Words \
outside all phrases get lines with the label O. Copy every word and punctuation mark exactly once, with the same \
spelling and the same spaces between them. Write nothing else.

Phrases are short and never nest. A phrase ends with its main word, and what comes after that word forms new phrases.
"""
LABEL_DESCRIPTIONS = {
    "NP": "noun phrase, from its first determiner or modifier to its main noun. A pronoun, also a relative one, is a "
    "noun phrase of its own. The ending 's of a possessor starts a new noun phrase: NASA | 's shuttle",
    "VP": "verbs, from the first auxiliary to the main verb, with the adverbs and the word not between them, and with "
    "an infinitive that follows directly: has not been seen; wants to buy. Objects are not part of it",
    "PP": "only the preposition: in; because of. Its noun phrase is a separate NP",
    "SBAR": "only the word that opens a subordinate clause: that; if; even though",
    "ADVP": "adverbs outside verb and noun phrases",
    "ADJP": "adjective with its adverbs, only outside noun phrases: very large",
    "PRT": "particle of a verb: took | off",
    "CONJP": "conjunction of several words: as well as",
    "INTJ": "interjection",
    "LST": "number or letter of a list item",
}
OUTSIDE_DESCRIPTION = (
    "punctuation, conjunctions such as and between phrases, and in a question the auxiliary before the subject"
)


def phrase_types(labels: Sequence[str]) -> set[str]:
    return {label[2:] for label in labels if label != "O"}


def choose_examples(train: Sequence[LabeledSentence], seed: int) -> list[LabeledSentence]:
    """Return training sentences that together have every label, short ones if possible."""
    ordered = sorted(train, key=lambda item: (len(item[0]) not in EXAMPLE_WORDS, stable_hash(seed, *item[0])))
    missing = {phrase for _, labels in train for phrase in phrase_types(labels)}
    chosen: list[LabeledSentence] = []
    others: list[LabeledSentence] = []
    for sentence in ordered:
        found = missing & phrase_types(sentence[1])
        (chosen if found else others).append(sentence)
        missing -= found
    return chosen + others[: max(0, MIN_EXAMPLES - len(chosen))]


def format_answer(words: Sequence[str], labels: Sequence[str]) -> str:
    lines: list[str] = []
    previous = ""
    for word, label in zip(words, labels, strict=True):
        if label.startswith("I-") or label == previous == "O":
            lines[-1] += f" {word}"
        else:
            lines.append(f"{label.removeprefix('B-')}\t{word}")
        previous = label
    return "\n".join(lines)


def build_prompt(train: Sequence[LabeledSentence], seed: int) -> str:
    """Return the part of the prompt that is the same for every sentence. The sentence is the last line after it."""
    phrases = Counter(phrase for _, labels in train for phrase in phrase_types(labels))
    descriptions = [f"- {phrase}: {LABEL_DESCRIPTIONS.get(phrase, '')}" for phrase, _ in phrases.most_common()]
    examples = [
        f"Sentence:\n{' '.join(words)}\nAnswer:\n{format_answer(words, labels)}\n"
        for words, labels in choose_examples(train, seed)
    ]
    labels = "\n".join(["Labels:", *descriptions, f"- O: {OUTSIDE_DESCRIPTION}"])
    return "\n".join([INSTRUCTIONS, labels, "", *examples, "Write only the answer for this sentence:\n"])


def read_answer(answer: str) -> LabeledSentence | None:
    """Return the words and labels of an answer, or ``None`` if a line is not a label, a tab and words."""
    words: list[str] = []
    labels: list[str] = []
    for line in answer.strip().splitlines():
        phrase, _, text = line.partition("\t")
        phrase, line_words = phrase.strip(), text.split()
        if not phrase or not line_words:
            return None
        words += line_words
        rest = len(line_words) - 1
        labels += ["O"] * (rest + 1) if phrase == "O" else [f"B-{phrase}", *[f"I-{phrase}"] * rest]
    return (words, labels) if words else None


def find_rejection(sentence: LabeledSentence, answer: str, known_labels: set[str]) -> str | None:
    """Return why a sentence with the labels of the rules is not kept, or ``None`` if it is."""
    labeled = read_answer(answer)
    # Without readable lines there are no words to compare, so this comes before the words.
    if labeled is None:
        return UNREADABLE
    words, labels = labeled
    if words != sentence[0]:
        return WORDS_CHANGED
    if not known_labels.issuperset(labels):
        return UNKNOWN_LABEL
    return None if labels == sentence[1] else DIFFERS


# --- progress ----------------------------------------------------------------------------------------------------


class Progress:
    """The answers of the LLM so far, by sentence, in a directory that belongs to one run with its settings."""

    def __init__(self, directory: Path, settings: Mapping[str, object]) -> None:
        self.directory = directory
        self.answers: dict[str, str] = {}
        self._answers_file = directory / "answers.jsonl"
        settings_file = directory / "settings.json"
        if settings_file.exists():
            saved = json.loads(settings_file.read_text(encoding="utf-8"))
            changed = [name for name, value in settings.items() if saved.get(name) != value]
            if changed:
                raise click.ClickException(
                    f"{directory} has the progress of a run with another {', '.join(changed)}. "
                    "Repeat the command of that run, or delete the directory to start again."
                )
            self._read_answers()
        else:
            directory.mkdir(parents=True, exist_ok=True)
            new_file = directory / "settings.json.new"
            new_file.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            new_file.replace(settings_file)

    def _read_answers(self) -> None:
        if not self._answers_file.exists():
            return
        content = self._answers_file.read_bytes()
        complete = content[: content.rfind(b"\n") + 1]
        if complete != content:
            # The last write was cut off.
            os.truncate(self._answers_file, len(complete))
        for line in complete.splitlines():
            record = json.loads(line)
            self.answers[record["sentence"]] = record["answer"]

    def save(self, sentence: str, answer: str) -> None:
        record = json.dumps({"sentence": sentence, "answer": answer}, ensure_ascii=False)
        with self._answers_file.open("a", encoding="utf-8") as file:
            file.write(record + "\n")
            file.flush()
            os.fsync(file.fileno())
        self.answers[sentence] = answer


# --- LLM ---------------------------------------------------------------------------------------------------------


class WrongFormatError(Exception):
    """The server replied, but not in the format of the OpenAI API."""


async def request_answers(
    ask: Callable[[str], Any], sentences: Sequence[LabeledSentence], progress: Progress, concurrency: int
) -> None:
    """Ask for the sentences without a saved answer. After a failure the running requests end, but no new ones start."""
    texts = [" ".join(words) for words, _ in sentences]
    waiting = iter([text for text in dict.fromkeys(texts) if text not in progress.answers])
    done = sum(text in progress.answers for text in texts)
    failures: list[Exception] = []

    async def work() -> None:
        nonlocal done
        while not failures and (text := next(waiting, None)) is not None:
            try:
                answer = await ask(text)
            except Exception as error:
                failures.append(error)
                return
            progress.save(text, answer)
            done += 1
            if done % PROGRESS_STEP == 0:
                click.echo(f"Labeled {done} of {len(texts)} sentences", err=True)

    await asyncio.gather(*(work() for _ in range(concurrency)))
    if failures:
        # Only the kind of the error, because servers can repeat the API key in its text.
        status = getattr(failures[0], "status_code", None)
        if isinstance(failures[0], WrongFormatError):
            reason = "the reply is not in the format of the OpenAI API, so the address may be wrong"
        else:
            reason = f"HTTP status {status}" if status else type(failures[0]).__name__
        raise click.ClickException(
            f"The request to the LLM {config.agent_model} failed ({reason}). Check AGENT_BASE_URL, AGENT_MODEL and "
            f"AGENT_API_KEY. The same command continues the run: {len(progress.answers)} answers are saved."
        )


def score_validation(sentences: Sequence[LabeledSentence], answers: Mapping[str, str]) -> float:
    """Print the scores of the LLM for each label, and return the overall F1 in percent."""
    # These modules load transformers.
    from lang3s.nlp.pipeline.heavy_tagger.task import bio_to_spans
    from lang3s.training.embedding.compare import print_table

    correct, found, expected = Counter[str](), Counter[str](), Counter[str]()
    for words, gold_labels in sentences:
        labeled = read_answer(answers[" ".join(words)])
        gold = set(bio_to_spans(gold_labels))
        # Labels for other words than those of the sentence are worth nothing.
        predicted = set(bio_to_spans(labeled[1])) if labeled and labeled[0] == words else set()
        for counter, spans in ((correct, gold & predicted), (found, predicted), (expected, gold)):
            for phrase, _, _ in spans:
                counter.update([phrase, "total"])

    def percent(part: int, whole: int) -> float:
        return 100 * part / whole if whole else 0.0

    def scores(phrase: str) -> tuple[float, float, float]:
        hits = correct[phrase]
        return (
            percent(hits, found[phrase]),
            percent(hits, expected[phrase]),
            percent(2 * hits, found[phrase] + expected[phrase]),
        )

    rows = {
        phrase: [f"{score:.1f}" for score in scores(phrase)]
        for phrase in sorted((expected.keys() | found.keys()) - {"total"})
    }
    rows["total"] = [f"{score:.1f}" for score in scores("total")]
    click.echo(f"The LLM on {len(sentences)} GUM validation sentences (precision, recall and F1 in percent):")
    print_table(("P", "R", "F1"), rows)
    return scores("total")[2]


async def label_data(
    gum: GumData,
    nlp: Language,
    prompt: str,
    progress: Progress,
    *,
    min_f1: float,
    sentences: int,
    seed: int,
    concurrency: int,
) -> tuple[float, list[LabeledSentence]]:
    """Return the F1 on the validation data and the Wikinews sentences with the labels of the rules.

    Afterwards ``progress`` has the answers for all of them.
    """
    from pydantic_ai import ModelSettings, UnexpectedModelBehavior

    from lang3s.ml.agent import get_agent

    settings = ModelSettings(
        temperature=0.0,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_tokens=MAX_ANSWER_TOKENS,
        # Without this, Qwen models reason at length first. ``thinking=False`` has no effect for a local server:
        # pydantic-ai does not know that the model can think, so it sends nothing.
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    # One event loop for all requests, because the connections of the agent belong to it.
    async with get_agent() as agent:

        async def ask(text: str) -> str:
            try:
                return (await agent.run(prompt + text, model_settings=settings)).output
            except UnexpectedModelBehavior as error:
                # Only the text of the error tells a reply in another format from an empty or cut off answer.
                if error.message.startswith("Invalid response from"):
                    raise WrongFormatError from error
                return ""

        await request_answers(ask, gum.validation, progress, concurrency)
        f1 = score_validation(gum.validation, progress.answers)
        if f1 < min_f1:
            raise click.ClickException(
                f"The F1 of {f1:.2f} on the GUM validation sentences is below the minimum of {min_f1:g} (--min-f1). "
                f"No Wikinews sentences were labeled. The answers of the LLM are in {progress.directory}"
            )
        click.echo(f"Looking for {sentences} Wikinews sentences", err=True)
        texts = load_articles(seed, gum.wikinews_titles)
        candidates = list(islice(find_candidates(texts, nlp, gum.held_out), sentences))
        click.echo(f"Found {len(candidates)} Wikinews sentences to label", err=True)
        await request_answers(ask, candidates, progress, concurrency)
    return f1, candidates


# --- command -----------------------------------------------------------------------------------------------------


def refuse_existing_directory(directory: Path) -> None:
    if directory.exists():
        raise click.ClickException(f"Output directory already exists: {directory}")


def write_data(
    kept: list[LabeledSentence], manifest: Mapping[str, object], output_dir: Path, progress: Progress
) -> None:
    """Write the data to ``output_dir``, which appears only when both files are complete, and remove the progress."""
    with tempfile.TemporaryDirectory(dir=progress.directory) as temporary:
        directory = Path(temporary) / "data"
        write_conll(kept, directory / "train.conll")
        text = json.dumps(manifest, indent=2, ensure_ascii=False)
        (directory / "manifest.json").write_text(text + "\n", encoding="utf-8")
        # Labeling takes hours, and a rename would replace an empty directory that was created in the meantime.
        refuse_existing_directory(output_dir)
        directory.rename(output_dir)
    shutil.rmtree(progress.directory)


@click.command("phrase-chunk-label-data")
@click.option(
    "--gum-data-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory written by phrase-chunk-build-data.",
)
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory to create for the labeled sentences.",
)
@click.option("--llm-license", required=True, help="License of the LLM in AGENT_MODEL, for the manifest.")
@click.option(
    "--min-f1",
    type=click.FloatRange(0, 100),
    default=80,
    show_default=True,
    help="Stop if the overall F1 of the LLM on the GUM validation sentences is lower, in percent.",
)
@click.option(
    "--sentences",
    type=click.IntRange(min=1),
    default=10_000,
    show_default=True,
    help="Wikinews sentences to label. Fewer are kept.",
)
@click.option("--seed", type=int, default=0, show_default=True, help="Decides the sentences and the prompt's examples.")
@click.option("--concurrency", type=click.IntRange(min=1), default=4, show_default=True, help="Requests at a time.")
def phrase_chunk_label_data_cli(
    gum_data_dir: Path,
    output_dir: Path,
    llm_license: str,
    min_f1: float,
    sentences: int,
    seed: int,
    concurrency: int,
) -> None:
    """Label English Wikinews sentences with the LLM in AGENT_MODEL, as training data for the phrase chunker."""
    refuse_existing_directory(output_dir)
    if not llm_license.strip():
        raise click.ClickException("The license of the LLM is empty (--llm-license)")
    if not config.agent_base_url:
        raise click.ClickException("The LLM is not configured. Set AGENT_BASE_URL and AGENT_MODEL.")
    try:
        gum = load_gum(gum_data_dir)
        nlp = load_parser()
        prompt = build_prompt(gum.train, seed)
        settings = {
            "model": config.agent_model,
            "LLM license": llm_license,
            "seed": seed,
            "GUM data": gum.checksums,
            "dataset": [DATASET_NAME, DATASET_REVISION],
            "prompt": stable_hash(prompt),
        }
        progress = Progress(output_dir.parent / f".{output_dir.name}.partial", settings)
        f1, candidates = asyncio.run(
            label_data(
                gum, nlp, prompt, progress, min_f1=min_f1, sentences=sentences, seed=seed, concurrency=concurrency
            )
        )

        known_labels = {label for _, labels in gum.train for label in labels}
        results = [find_rejection(item, progress.answers[" ".join(item[0])], known_labels) for item in candidates]
        kept = [item for item, rejection in zip(candidates, results, strict=True) if rejection is None]
        rejected = {reason: results.count(reason) for reason in REJECTIONS}
        for name, count in {"kept": len(kept), **rejected}.items():
            click.echo(f"{name} {count}")
        if not kept:
            raise click.ClickException(f"No sentence was kept. The answers of the LLM are in {progress.directory}")
        manifest = {
            "source": SOURCE,
            "dataset": DATASET_NAME,
            "revision": DATASET_REVISION,
            "license": LICENSE,
            "llm": {"name": config.agent_model, "license": llm_license},
            "validation_f1": round(f1, 2),
            "kept": len(kept),
            "rejected": rejected,
            "seed": seed,
        }
        write_data(kept, manifest, output_dir, progress)
    except OSError as error:
        raise click.ClickException(f"Could not label the data: {type(error).__name__}: {error}") from error
    click.echo(f"Wrote {len(kept)} sentences to {output_dir}")
