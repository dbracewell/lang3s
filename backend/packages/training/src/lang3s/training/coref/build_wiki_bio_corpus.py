"""Stream English Wikipedia and write biography paragraphs, one whitespace-normalized paragraph per line.

Run ``python -m lang3s.training.coref.build_wiki_bio_corpus --output PATH [--max-words N] [--config 20231101.en]
[--sample-rate R] [--seed S]``. The corpus feeds ``build_gender_data --corpus``. A biography is detected heuristically
from the lead sentence: the subject, then a parenthetical with a year and a life marker ("born 1970", "1879 – 1955"),
then "is"/"was". ``--sample-rate`` keeps an article only when SHA-256 of the seed and title maps below R, so a
word-limited corpus samples the whole dump reproducibly, independent of stream order. Wikipedia text is licensed under
CC BY-SA 4.0; ``PATH.meta.json`` records the source and attribution.
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

DATASET_NAME = "wikimedia/wikipedia"
DEFAULT_CONFIG = "20231101.en"
DEFAULT_MAX_WORDS = 50_000_000
MIN_PARAGRAPH_WORDS = 20
LICENSE = "CC BY-SA 4.0"
ATTRIBUTION = (
    "Contains text from Wikipedia (https://www.wikipedia.org/), contributed by Wikipedia editors and licensed under "
    "CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/), obtained through the wikimedia/wikipedia "
    "dataset on the Hugging Face Hub."
)

# The lead names the subject first, then a parenthetical with a year and a life marker, then "is"/"was".
_LEAD = re.compile(
    r"^(?P<subject>[^()\n]{2,150}?)\((?P<paren>(?:[^()]|\([^()]*\))*)\)(?P<rest>[^\n]{0,120}?)\b(?:is|was)\b"
)
# A subject containing "is"/"was" or a sentence break means the parenthetical belongs to something else. A period
# after an initial ("John F. Kennedy") or a short suffix or title ("King Jr.") is not a sentence break.
_SUBJECT_REJECT = re.compile(r"\b(?:is|was)\b|(?<!\b[A-Z])(?<!\bJr)(?<!\bSr)(?<!\bDr)(?<!\bSt)\.\s")
_LIFE = re.compile(r"\b(?:born|died)\b|\b[bd]\.|\d{3,4}\s*[–—-]|[–—-]\s*(?:\w+\s+){0,2}\d{3,4}")
_YEAR = re.compile(r"\b\d{3,4}\b")
# Events and institutions also have year spans in their leads ("American Civil War (1861–1865) was ...").
_NOT_PERSON = re.compile(
    r"\b(?:War|Wars|Revolution|Battle|Siege|Empire|Dynasty|Kingdom|Republic|Period|Era|Age|Crisis|Rebellion|Revolt"
    r"|Treaty|Campaign|Expedition|Uprising|Conflict|Invasion|Occupation|Movement|Council|Election|Olympics)\b"
)
_LEAD_CHARS = 500
_DISAMBIGUATION_CHARS = 200


@dataclass
class CorpusStats:
    """Counts of articles read, articles that passed sampling, biographies kept, and words written."""

    articles: int = 0
    sampled: int = 0
    biographies: int = 0
    words: int = 0


def is_sampled(title: str, seed: int, rate: float) -> bool:
    """True when SHA-256("{seed}:{title}") maps below ``rate``; every title is kept when ``rate`` is at least 1."""
    if rate >= 1.0:
        return True
    digest = hashlib.sha256(f"{seed}:{title}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def is_biography(title: str, text: str) -> bool:
    """True when the article's lead looks like a person's biography."""
    if "(disambiguation)" in title:
        return False
    lead = " ".join(text[:_LEAD_CHARS].split())
    if "may refer to" in lead[:_DISAMBIGUATION_CHARS]:
        return False
    match = _LEAD.match(lead)
    if match is None:
        return False
    subject = match["subject"]
    if _SUBJECT_REJECT.search(subject) or _NOT_PERSON.search(subject):
        return False
    paren = match["paren"]
    return bool(_YEAR.search(paren) and _LIFE.search(paren))


def paragraphs(text: str) -> Iterator[str]:
    """Yield each line of ``text`` with whitespace normalized, keeping those of at least MIN_PARAGRAPH_WORDS words."""
    for line in text.split("\n"):
        tokens = line.split()
        if len(tokens) >= MIN_PARAGRAPH_WORDS:
            yield " ".join(tokens)


def build_corpus(
    rows: Iterable[Mapping[str, str]],
    out: TextIO,
    max_words: int,
    *,
    sample_rate: float = 1.0,
    seed: int = 0,
) -> CorpusStats:
    """Write paragraphs of sampled biographies from ``rows`` to ``out``, stopping after the article that reaches
    ``max_words``."""
    stats = CorpusStats()
    for row in rows:
        stats.articles += 1
        title = row["title"]
        if is_sampled(title, seed, sample_rate):
            stats.sampled += 1
            text = row["text"]
            if is_biography(title, text):
                stats.biographies += 1
                paragraph_count = 0
                for paragraph in paragraphs(text):
                    paragraph_count += 1
                    out.write(paragraph + "\n")
                    stats.words += len(paragraph.split())
                    if paragraph_count >= 5:
                        # Max 5 paragraphs per article to avoid long articles dominating the corpus.
                        break

        if stats.words >= max_words:
            break
    return stats


def load_dataset_rows(config: str) -> Iterable[Mapping[str, Any]]:
    """Stream the Wikipedia dataset (``datasets`` is imported lazily so the module stays light)."""
    from datasets import load_dataset

    return load_dataset(DATASET_NAME, config, split="train", streaming=True)


def _int_at_least(minimum: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}") from None
        if value < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}, got {value}")
        return value

    return parse


def _sample_rate(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {text!r}") from None
    if math.isnan(value) or not 0.0 < value <= 1.0:
        raise argparse.ArgumentTypeError(f"must be in (0, 1], got {text!r}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--output", type=Path, required=True, help="Path of the corpus text file to write.")
    parser.add_argument(
        "--max-words",
        type=_int_at_least(1),
        default=DEFAULT_MAX_WORDS,
        help="Stop after the article that brings the corpus to N words.",
    )
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="wikimedia/wikipedia dataset config (dump.language).")
    parser.add_argument(
        "--sample-rate",
        type=_sample_rate,
        default=1.0,
        help="Keep each article with this probability, in (0, 1], chosen by a hash of the seed and title.",
    )
    parser.add_argument("--seed", type=int, default=0, help="Seed for the title hash used by --sample-rate.")
    args = parser.parse_args(argv)
    if args.output.is_dir():
        parser.error(f"--output must be a file path, not a directory: {args.output}")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    output: Path = args.output
    output.parent.mkdir(parents=True, exist_ok=True)

    # Write to a temporary file next to the output so a failed or interrupted run never leaves a partial corpus.
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=output.parent, prefix=f".{output.name}.", suffix=".tmp", delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            stats = build_corpus(
                load_dataset_rows(args.config), tmp, args.max_words, sample_rate=args.sample_rate, seed=args.seed
            )
        os.replace(tmp_path, output)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    meta = {
        "dataset": DATASET_NAME,
        "config": args.config,
        "max_words": args.max_words,
        "sample_rate": args.sample_rate,
        "seed": args.seed,
        "articles": stats.articles,
        "sampled": stats.sampled,
        "biographies": stats.biographies,
        "words": stats.words,
        "license": LICENSE,
        "attribution": ATTRIBUTION,
    }
    Path(str(output) + ".meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"articles={stats.articles} sampled={stats.sampled} biographies={stats.biographies} "
        f"words={stats.words:,} -> {output}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    exit_code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # Skip interpreter shutdown: background threads left by datasets' streaming reader can hang it indefinitely.
    os._exit(exit_code)
