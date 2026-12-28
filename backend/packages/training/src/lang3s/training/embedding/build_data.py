"""Build the embedding model's training data: openly licensed English, Spanish and Japanese texts with teacher vectors.

Run ``python -m lang3s.training embedding-build-data --output-dir DIR``. Texts are the sentences of the pinned
``SOURCES``; the vectors come from the teacher model. ``DIR`` appears only when the build is complete. It holds
``train`` and ``heldout`` as ``.jsonl`` (texts) and ``.npy`` (float16 vectors, one row per line), and ``manifest.json``.
"""

import hashlib
import json
import logging
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import click
import numpy as np

if TYPE_CHECKING:
    import torch

logger = logging.getLogger(__name__)

type Row = Mapping[str, Any]
type Embed = Callable[[Sequence[str]], np.ndarray]

TEACHER_NAME = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
TEACHER_REVISION = "4328cf26390c98c5e3c738b4460a05b95f4911f5"
TEACHER_LICENSE = "Apache 2.0"
TEACHER_MAX_TOKENS = 128

LANGUAGES = {"en": "English", "es": "Spanish", "ja": "Japanese"}
MIN_LANGUAGE_SHARE = 0.25
# Wikipedia fills what the other sources of a language leave open.
MAX_SOURCE_SHARE = 0.3
MAX_TEXTS_PER_ARTICLE = 20
SHUFFLE_BUFFER = 10_000
EMBED_CHUNK = 8192


# --- sources -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """One pinned dataset; ``read`` returns the passages of a row that are in ``language``."""

    language: str
    name: str
    dataset: str
    config: str | None
    revision: str
    license: str
    read: Callable[[Row], Iterable[str]]
    max_per_row: int | None = None


@dataclass(frozen=True)
class Text:
    text: str
    language: str
    source: str


WIKIPEDIA = "wikimedia/wikipedia"


def _wikipedia(language: str) -> Source:
    return Source(
        language=language,
        name="wikipedia",
        dataset=WIKIPEDIA,
        config=f"20231101.{language}",
        revision="b04c8d1ceb2f5cd4588862100d08de323dccfbaa",
        license="CC BY-SA 3.0 and GFDL",
        read=lambda row: [row["text"]],
        max_per_row=MAX_TEXTS_PER_ARTICLE,
    )


def _wikinews(language: str, dataset: str, revision: str, read: Callable[[Row], Iterable[str]]) -> Source:
    return Source(language, "wikinews", dataset, None, revision, "CC BY 2.5", read)


def _tatoeba(language: str) -> Source:
    return Source(
        language=language,
        name="tatoeba",
        dataset="sentence-transformers/parallel-sentences-tatoeba",
        config=f"en-{language}",
        revision="cec1343ab5a7a8befe99af4a2d0ca847b6c84743",
        license="CC BY 2.0",
        read=lambda row: [row["non_english"]],
    )


# Wikipedia comes last in each language because it fills the rest.
SOURCES = (
    _wikinews(
        "en",
        "izumi-lab/wikinews-en-20230728",
        "682cb1079b7b726cdb337275b2343043d10f9fd6",
        lambda row: [row["text"]],
    ),
    Source(
        language="en",
        name="all-nli",
        dataset="sentence-transformers/all-nli",
        config="triplet",
        revision="d482672c8e74ce18da116f430137434ba2e52fab",
        license="SNLI: CC BY-SA 4.0; MultiNLI: CC BY 3.0, CC BY-SA 3.0, MIT and other",
        read=lambda row: [row["anchor"], row["positive"], row["negative"]],
    ),
    _wikipedia("en"),
    _wikinews(
        "es",
        "Fumika/Wikinews-multilingual",
        "a77f72fe12cdba09b1d5819876520671706a1529",
        lambda row: row["text"] if row["lang"] == "es" else [],
    ),
    _tatoeba("es"),
    _wikipedia("es"),
    _wikinews(
        "ja",
        "izumi-lab/wikinews-ja-20230728",
        "f4099716864f2e27e48406d0773dd6cf3912cfb2",
        lambda row: [row["text"]],
    ),
    _tatoeba("ja"),
    _wikipedia("ja"),
)


def load_rows(dataset: str, config: str | None, revision: str, seed: int) -> Iterable[Row]:
    """The rows of a pinned dataset in an order decided by ``seed``. Wikipedia is streamed, since it is very large."""
    from datasets import load_dataset

    if dataset == WIKIPEDIA:
        stream = load_dataset(dataset, config, revision=revision, split="train", streaming=True)
        return stream.shuffle(seed=seed, buffer_size=SHUFFLE_BUFFER)
    rows = load_dataset(dataset, config, revision=revision, split="train").shuffle(seed=seed)
    return cast(Iterable[Row], rows)


# --- texts -------------------------------------------------------------------------------------------------------

# A Japanese sentence end inside a quote does not break before the closing bracket: 「行く。」と言った。
_SENTENCE_BREAK = re.compile(r"\n|(?<=[。！？])(?![。！？」』）])|(?<=[.!?])\s+")


def split_sentences(passage: str) -> Iterator[str]:
    for sentence in _SENTENCE_BREAK.split(passage):
        yield " ".join(sentence.split())


def _new_texts(source: Source, row: Row, seen: set[str], min_chars: int, max_chars: int) -> Iterator[Text]:
    for passage in source.read(row):
        for text in split_sentences(passage):
            if min_chars <= len(text) <= max_chars and text not in seen:
                seen.add(text)
                yield Text(text, source.language, source.name)


def collect_texts(per_language: int, min_chars: int, max_chars: int, seed: int) -> list[Text]:
    """Read unique texts from every source, or stop with an error that names the source that failed."""
    texts: list[Text] = []
    seen: set[str] = set()
    remaining = dict.fromkeys(LANGUAGES, per_language)
    for source in SOURCES:
        limit = remaining[source.language]
        if source.name != "wikipedia":
            limit = int(per_language * MAX_SOURCE_SHARE)
        label = f"{source.name} ({LANGUAGES[source.language]}, {source.dataset})"
        found: list[Text] = []
        try:
            for row in load_rows(source.dataset, source.config, source.revision, seed):
                new_texts = _new_texts(source, row, seen, min_chars, max_chars)
                found.extend(islice(new_texts, min(limit - len(found), source.max_per_row or limit)))
                if len(found) == limit:
                    break
        except Exception as error:
            logger.exception("Reading %s failed", label)
            raise click.ClickException(f"Could not load source {label}: {type(error).__name__}") from error
        if not found:
            raise click.ClickException(f"Source {label} gave no usable texts")
        click.echo(f"{source.language} {source.name} {len(found)}")
        remaining[source.language] -= len(found)
        texts.extend(found)
    return texts


def check_balance(texts: Sequence[Text]) -> None:
    """Print each language's total and stop when a language has too small a share."""
    totals = Counter(text.language for text in texts)
    for language in LANGUAGES:
        click.echo(f"{language} total {totals[language]}")
    for language, name in LANGUAGES.items():
        share = totals[language] / len(texts)
        if share < MIN_LANGUAGE_SHARE:
            raise click.ClickException(
                f"{name} ({language}) makes up only {share:.1%} of the texts, below {MIN_LANGUAGE_SHARE:.0%}"
            )


def split_held_out(texts: Iterable[Text], held_out: float, seed: int) -> dict[str, list[Text]]:
    """Order the texts by a hash of the seed and text, then hold out the first part."""
    ordered = sorted(texts, key=lambda text: hashlib.sha256(f"{seed}\n{text.text}".encode()).digest())
    count = max(1, int(len(ordered) * held_out))
    return {"train": ordered[count:], "heldout": ordered[:count]}


# --- vectors -----------------------------------------------------------------------------------------------------


def pick_device() -> str:
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def mean_pool(hidden: "torch.Tensor", attention_mask: "torch.Tensor") -> "torch.Tensor":
    """The mean of each text's token vectors, without the padding."""
    mask = attention_mask.unsqueeze(-1)
    return (hidden * mask).sum(dim=1) / mask.sum(dim=1)


def batched_embed(
    tokenizer: Any, encode: "Callable[[Any], torch.Tensor]", device: str, batch_size: int, max_tokens: int
) -> Embed:
    """Return a function from texts to float32 vectors, one row per text. ``encode`` gets one tokenized batch."""
    import torch

    def embed(texts: Sequence[str]) -> np.ndarray:
        # Texts of similar length share a batch, so little work is spent on padding.
        order = np.argsort([len(text) for text in texts])
        batches: list[np.ndarray] = []
        with torch.inference_mode():
            for start in range(0, len(texts), batch_size):
                batch = tokenizer(
                    [texts[i] for i in order[start : start + batch_size]],
                    padding=True,
                    truncation=True,
                    max_length=max_tokens,
                    return_tensors="pt",
                ).to(device)
                batches.append(encode(batch).float().cpu().numpy())
        return np.concatenate(batches)[np.argsort(order)]

    return embed


def load_teacher(batch_size: int) -> Embed:
    """Load the teacher and return a function from texts to float32 mean-pooled vectors, one row per text."""
    from transformers import AutoModel, AutoTokenizer

    device = pick_device()
    tokenizer = AutoTokenizer.from_pretrained(TEACHER_NAME, revision=TEACHER_REVISION)
    model = AutoModel.from_pretrained(TEACHER_NAME, revision=TEACHER_REVISION).to(device).eval()

    def encode(batch: Any) -> "torch.Tensor":
        return mean_pool(model(**batch).last_hidden_state, batch["attention_mask"])

    return batched_embed(tokenizer, encode, device, batch_size, TEACHER_MAX_TOKENS)


# --- output files ------------------------------------------------------------------------------------------------


def write_split(directory: Path, split: str, texts: Sequence[Text], embed: Embed) -> None:
    with (directory / f"{split}.jsonl").open("w", encoding="utf-8") as file:
        for text in texts:
            record = {"text": text.text, "language": text.language, "source": text.source}
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    output: np.memmap | None = None
    for start in range(0, len(texts), EMBED_CHUNK):
        # Check the float16 values: a finite float32 can be too large for float16 and become infinite.
        with np.errstate(over="ignore"):
            vectors = embed([text.text for text in texts[start : start + EMBED_CHUNK]]).astype(np.float16)
        if not np.isfinite(vectors).all():
            raise ValueError("the teacher returned vectors that are not finite")
        if output is None:
            shape = (len(texts), vectors.shape[1])
            output = np.lib.format.open_memmap(directory / f"{split}.npy", mode="w+", dtype=np.float16, shape=shape)
        output[start : start + len(vectors)] = vectors
        click.echo(f"Embedded {start + len(vectors)} of {len(texts)} {split} texts", err=True)
    if output is not None:
        output.flush()


def build_manifest(splits: Mapping[str, Sequence[Text]], settings: Mapping[str, Any]) -> dict[str, Any]:
    counts = Counter((text.language, text.source) for texts in splits.values() for text in texts)
    return {
        **settings,
        "texts": {split: len(texts) for split, texts in splits.items()},
        "teacher": {"name": TEACHER_NAME, "revision": TEACHER_REVISION, "license": TEACHER_LICENSE},
        "sources": [
            {
                "language": source.language,
                "name": source.name,
                "dataset": source.dataset,
                "config": source.config,
                "revision": source.revision,
                "license": source.license,
                "texts": counts[source.language, source.name],
            }
            for source in SOURCES
        ],
    }


# --- command -----------------------------------------------------------------------------------------------------


@click.command("embedding-build-data")
@click.option(
    "--output-dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Directory to create. It must not exist yet.",
)
@click.option(
    "--texts-per-language",
    type=click.IntRange(min=10),
    default=500_000,
    show_default=True,
    help="Texts to collect for each language.",
)
@click.option("--min-chars", type=click.IntRange(min=1), default=5, show_default=True, help="Shortest text to keep.")
@click.option("--max-chars", type=click.IntRange(min=1), default=400, show_default=True, help="Longest text to keep.")
@click.option(
    "--held-out",
    type=click.FloatRange(0, 1, min_open=True, max_open=True),
    default=0.02,
    show_default=True,
    help="Fraction of all texts to hold out from training.",
)
@click.option("--seed", type=int, default=0, show_default=True, help="Decides which texts are read and their order.")
@click.option(
    "--batch-size",
    type=click.IntRange(min=1),
    default=64,
    show_default=True,
    help="Texts per teacher batch.",
)
def embedding_build_data_cli(
    output_dir: Path,
    texts_per_language: int,
    min_chars: int,
    max_chars: int,
    held_out: float,
    seed: int,
    batch_size: int,
) -> None:
    """Build the embedding model's training data from openly licensed text."""
    if min_chars > max_chars:
        raise click.UsageError("--min-chars must not be larger than --max-chars.")
    if output_dir.exists():
        raise click.ClickException(f"Output directory already exists: {output_dir}")
    settings = {
        "seed": seed,
        "texts_per_language": texts_per_language,
        "min_chars": min_chars,
        "max_chars": max_chars,
        "held_out": held_out,
    }
    try:
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        # The finished directory is moved out of the temporary one, which is removed however the build ends.
        with tempfile.TemporaryDirectory(dir=output_dir.parent, prefix=f".{output_dir.name}.") as temporary:
            directory = Path(temporary) / "data"
            directory.mkdir()
            texts = collect_texts(texts_per_language, min_chars, max_chars, seed)
            check_balance(texts)
            splits = split_held_out(texts, held_out, seed)
            embed = load_teacher(batch_size)
            for split, split_texts in splits.items():
                write_split(directory, split, split_texts, embed)
            manifest = json.dumps(build_manifest(splits, settings), indent=2, ensure_ascii=False)
            (directory / "manifest.json").write_text(manifest + "\n", encoding="utf-8")
            directory.rename(output_dir)
    except click.ClickException:
        raise
    except Exception as error:
        logger.exception("Building the embedding data failed")
        raise click.ClickException(f"Could not build the data: {type(error).__name__}") from error
    click.echo(f"Wrote {len(texts)} texts to {output_dir}")
