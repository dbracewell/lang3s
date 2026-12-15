"""Build ``gender_data.json``: statistical gender, number, and animacy counts for coreference resolution.

Merges counts from parsed corpora (Bergsma and Lin dependency paths) and lexical seeds, drops entries whose total is
below ``--min-count``, and writes deterministically sorted JSON with schema metadata. An ``--output`` ending in ``.gz``
gets compact JSON compressed with gzip (mtime 0, no embedded file name), so builds from the same inputs are
byte-identical; any other name gets indented JSON. The file is written to a temporary file in the output directory and
moved into place with ``os.replace``, so a failed run never leaves a partial file::

    python -m lang3s.training.coref.build_gender_data --output gender_data.json.gz --corpus news.txt
"""

import argparse
import gzip
import io
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lang3s.training.coref.dependency_paths import extract_counts
from lang3s.training.coref.gender_counts import GenderData
from lang3s.training.coref.seeds import builtin_seeds, csv_name_seeds, nltk_names_seeds, wordnet_seeds

if TYPE_CHECKING:
    from spacy.language import Language


def load_spacy_model(name: str) -> "Language":
    """Load a spaCy pipeline by name (imported lazily so the module stays light)."""
    import spacy

    return spacy.load(name)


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


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Path of the JSON file to write; a .gz suffix writes compact gzip-compressed JSON.",
    )
    parser.add_argument(
        "--min-count", type=_int_at_least(1), default=1, help="Drop entries whose total count is below N."
    )
    parser.add_argument("--corpus", type=Path, action="append", default=[], help="Plain-text corpus file (repeatable).")
    parser.add_argument("--spacy-model", default="en_core_web_sm", help="spaCy pipeline used to parse corpora.")
    parser.add_argument(
        "--names-csv", type=Path, action="append", default=[], help="name,sex,count CSV file (repeatable)."
    )
    parser.add_argument("--nltk-names", action="store_true", help="Seed given names from the NLTK names corpus.")
    parser.add_argument("--wordnet", action="store_true", help="Seed head nouns from WordNet hypernyms.")
    parser.add_argument("--seed-count", type=_int_at_least(0), default=100, help="Count given to each built-in seed.")
    parser.add_argument("--no-builtin", action="store_true", help="Leave out the built-in gendered nouns and titles.")
    return parser.parse_args(argv)


def _corpus_lines(paths: Iterable[Path]) -> Iterator[str]:
    for path in paths:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield line.strip()


def _serialize(payload: dict[str, Any], output: Path) -> bytes:
    """Encode the payload: compact gzip-compressed JSON for ``.gz`` outputs, indented JSON otherwise."""
    if output.name.endswith(".gz"):
        text = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        # An empty filename leaves FNAME unset, mtime=0 drops the timestamp, and GzipFile always writes the
        # "unknown" OS byte (0xff), so builds from the same inputs are byte-identical on every platform.
        buffer = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as archive:
            archive.write(text.encode("utf-8"))
        return buffer.getvalue()
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_atomic(output: Path, data: bytes) -> None:
    """Write to a temporary file next to ``output`` and move it into place so a failure never leaves a partial file."""
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "wb", dir=output.parent, prefix=f".{output.name}.", suffix=".tmp", delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
            os.fchmod(tmp.fileno(), 0o644)
        os.replace(tmp_path, output)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    for path in [*args.corpus, *args.names_csv]:
        if not path.is_file():
            raise FileNotFoundError(f"input file not found: {path}")

    data = GenderData()
    if not args.no_builtin:
        data.update(builtin_seeds(weight=args.seed_count))
    for path in args.names_csv:
        data.update(csv_name_seeds(path))
    if args.nltk_names:
        data.update(nltk_names_seeds())
    if args.wordnet:
        data.update(wordnet_seeds())
    if args.corpus:
        nlp = load_spacy_model(args.spacy_model)
        data.update(extract_counts(nlp.pipe(_corpus_lines(args.corpus))))

    payload = data.filter_min_count(args.min_count).to_json_dict(args.min_count)
    data_bytes = _serialize(payload, args.output)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(args.output, data_bytes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
