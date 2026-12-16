"""Build an LLM-annotated English Wikinews coreference corpus as JSONL with inline ``<m c="ID">`` mention tags.

Run ``python -m lang3s.training.coref.build_wikinews_coref --output PATH [--sample-rate R] [--seed S] [--limit N]
[--max-chars C]``. Articles come from a pinned revision of a Wikinews dump on the Hugging Face Hub and are selected with
the seeded title hash of ``build_wiki_bio_corpus``. Each article is annotated through ``lang3s.ml.agent.get_agent``.
Each article's text is first normalized with ``lang3s.core.normalizers.normalize_text`` (the same normalization the
lang3s.nlp plain-text parser, and so the ranker pipeline, applies), and that normalized text is the article text
everywhere: the ``--max-chars`` check, the prompt and the validation. Stored records therefore have no paragraph breaks.
An annotation is kept only when stripping the markup reproduces the normalized article exactly, the tags are balanced
and do not overlap, and no cluster joins a ``PERSON`` with an ``ORG`` or ``GPE``. Rejected annotations go to
``PATH.rejected.jsonl``. Each article is appended and fsynced as one line, so a rerun resumes where the last run
stopped. ``PATH.meta.json`` records the source, dump date, license (Wikinews text is CC BY 2.5), seed and counts. The
output feeds ``train_coref_ranker --input``.
"""

import argparse
import json
import logging
import os
import re
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from lang3s.core.config import config
from lang3s.core.normalizers import normalize_text
from lang3s.training.coref.build_wiki_bio_corpus import is_sampled

logger = logging.getLogger(__name__)

DATASET_NAME = "izumi-lab/wikinews-en-20230728"
DATASET_REVISION = "682cb1079b7b726cdb337275b2343043d10f9fd6"
DUMP_DATE = "2023-07-28"
LICENSE = "CC BY 2.5"
ATTRIBUTION = (
    "Contains text from English Wikinews (https://en.wikinews.org/), contributed by Wikinews contributors and licensed "
    f"under CC BY 2.5 (https://creativecommons.org/licenses/by/2.5/), obtained through the {DATASET_NAME} dataset on "
    "the Hugging Face Hub."
)
DEFAULT_MAX_CHARS = 12_000
MENTION_TYPES = ("PERSON", "ORG", "GPE", "OTHER")
REJECTION_REASONS = ("text_mismatch", "unbalanced", "overlap", "type_conflict")


class CorefAnnotation(BaseModel):
    """The structured output the LLM returns for one article."""

    marked_text: str = Field(
        description=(
            "The article text reproduced exactly, character for character, with every referring expression wrapped "
            'as <m c="CLUSTER_ID" t="TYPE">mention</m>. Mentions of the same entity share a CLUSTER_ID. TYPE is one '
            "of PERSON, ORG, GPE or OTHER. Mentions may nest but must not cross."
        )
    )


PROMPT = """Annotate coreference in the news article below.

Mark every referring expression, including names, noun phrases and pronouns, with an inline tag of the form
<m c="CLUSTER_ID" t="TYPE">mention</m>. Give every mention of the same entity the same CLUSTER_ID. TYPE is PERSON,
ORG, GPE (countries, cities, states) or OTHER. Mentions may nest, but they must not cross, and a tag must never be
empty. Never put a person in the same cluster as an organization or a place.

Reproduce the article text exactly: removing the tags must give back the original text, character for character,
including every space and punctuation mark. Do not add, drop or change anything else.

<article>
{text}
</article>"""


# --- source and sampling -----------------------------------------------------------------------------------------


@dataclass
class SelectionStats:
    """Counts of articles read, articles that passed sampling, and sampled articles dropped as repeated titles."""

    articles: int = 0
    sampled: int = 0
    duplicates: int = 0


def load_articles() -> Iterable[Mapping[str, Any]]:
    """Stream the pinned Wikinews dataset revision (``datasets`` is imported lazily so the module stays light)."""
    from datasets import load_dataset

    yield from load_dataset(DATASET_NAME, revision=DATASET_REVISION, split="train", streaming=True)


def select_articles(
    rows: Iterable[Mapping[str, Any]],
    *,
    sample_rate: float,
    seed: int,
    stats: SelectionStats | None = None,
) -> Iterator[Mapping[str, Any]]:
    """Lazily yield the rows whose title passes the seeded hash sample, keeping only the first row of each title."""
    stats = stats if stats is not None else SelectionStats()
    seen: set[str] = set()
    for row in rows:
        stats.articles += 1
        title = row["title"]
        if not is_sampled(title, seed, sample_rate):
            continue
        stats.sampled += 1
        if title in seen:
            stats.duplicates += 1
            continue
        seen.add(title)
        yield row


# --- validation --------------------------------------------------------------------------------------------------

# Anything shaped like a start or end tag; ``m`` tags are checked in detail, other names are malformed markup.
_TAG = re.compile(r"</?\s*[A-Za-z][^<>]*>")
_OPEN = re.compile(r"<m((?:\s+[A-Za-z]+\s*=\s*(?:\"[^\"<>]*\"|'[^'<>]*'))*)\s*>")
_ATTR = re.compile(r"([A-Za-z]+)\s*=\s*(?:\"([^\"<>]*)\"|'([^'<>]*)')")
_CLOSE = re.compile(r"</m\s*>")
_ID = re.compile(r"[^\"'<>\s]+")
# The start of an ``m`` tag, terminated or not.
_M_TAG_START = re.compile(r"<\s*/?\s*m\b")
# Placeholder cluster id that ``coref_corpora.read_jsonl`` skips (it compares the stripped id exactly); mirrored here
# because the reader's constant is private, so nothing accepted by this builder is dropped by the reader.
PLACEHOLDER_CLUSTER = "COREF_ID"


def _open_attrs(tag: str) -> tuple[str, str] | None:
    """The ``(cluster id, type)`` of a well-formed open tag, or ``None``."""
    match = _OPEN.fullmatch(tag)
    if match is None:
        return None
    attrs: dict[str, str] = {}
    for attr in _ATTR.finditer(match.group(1)):
        name = attr.group(1)
        if name in attrs:
            return None
        attrs[name] = attr.group(2) if attr.group(2) is not None else attr.group(3)
    if set(attrs) != {"c", "t"}:
        return None
    cluster, mention_type = attrs["c"].strip(), attrs["t"].strip()
    if not _ID.fullmatch(cluster) or cluster == PLACEHOLDER_CLUSTER or mention_type not in MENTION_TYPES:
        return None
    return cluster, mention_type


def validate_annotation(article_text: str, marked_text: str) -> tuple[str | None, str | None]:
    """Check an LLM annotation and return ``(normalized, None)`` or ``(None, reason)``.

    The reasons are checked in order: ``unbalanced`` (malformed, unknown, stray, unclosed or unterminated tags, or
    the reserved placeholder cluster id ``COREF_ID``), ``overlap`` (two tags on an identical span, or an empty
    mention), ``text_mismatch`` (the text without tags is not the article) and ``type_conflict`` (a cluster joins a
    PERSON mention with an ORG or GPE mention). The normalized annotation keeps only the cluster id: ``<m c="ID">``.
    The comparison is exact; ``main`` passes the article text already normalized with ``normalize_text``, the same text
    it sends in the prompt, so tag-like text in that normalized article (for example ``<b>`` decoded from ``&lt;b&gt;``)
    is treated as content.
    """
    plain: list[str] = []
    normalized: list[str] = []
    offset = 0
    last = 0
    stack: list[tuple[str, str, int]] = []
    mentions: list[tuple[str, str, int, int]] = []
    for match in _TAG.finditer(marked_text):
        tag = match.group(0)
        is_close = _CLOSE.fullmatch(tag) is not None
        attrs = None if is_close else _open_attrs(tag)
        if not is_close and attrs is None:
            if _M_TAG_START.match(tag) or tag not in article_text:
                return None, "unbalanced"
            continue  # Tag-like text that is part of the article itself.
        chunk = marked_text[last : match.start()]
        plain.append(chunk)
        normalized.append(chunk)
        offset += len(chunk)
        last = match.end()
        if attrs is not None:
            cluster, mention_type = attrs
            stack.append((cluster, mention_type, offset))
            normalized.append(f'<m c="{cluster}">')
        else:
            if not stack:
                return None, "unbalanced"
            cluster, mention_type, start = stack.pop()
            mentions.append((cluster, mention_type, start, offset))
            normalized.append("</m>")
    if stack:
        return None, "unbalanced"
    rest = marked_text[last:]
    plain.append(rest)
    normalized.append(rest)
    # An ``m`` tag left unterminated (no ``>``) stays in the text; it is malformed markup unless the article has it too.
    if len(_M_TAG_START.findall("".join(plain))) > len(_M_TAG_START.findall(article_text)):
        return None, "unbalanced"

    spans: set[tuple[int, int]] = set()
    for _, _, start, end in mentions:
        if start == end or (start, end) in spans:
            return None, "overlap"
        spans.add((start, end))

    if "".join(plain) != article_text:
        return None, "text_mismatch"

    types: dict[str, set[str]] = {}
    for cluster, mention_type, _, _ in mentions:
        types.setdefault(cluster, set()).add(mention_type)
    if any("PERSON" in found and found & {"ORG", "GPE"} for found in types.values()):
        return None, "type_conflict"

    return "".join(normalized), None


# --- output files ------------------------------------------------------------------------------------------------


def _rejected_path(output: Path) -> Path:
    return Path(str(output) + ".rejected.jsonl")


def _meta_path(output: Path) -> Path:
    return Path(str(output) + ".meta.json")


def _truncate_partial_line(path: Path) -> None:
    """Drop a trailing line without a newline, left by an interrupted write."""
    if not path.exists():
        return
    data = path.read_bytes()
    if not data or data.endswith(b"\n"):
        return
    with path.open("r+b") as handle:
        handle.truncate(data.rfind(b"\n") + 1)
        handle.flush()
        os.fsync(handle.fileno())


def _read_ids(path: Path) -> tuple[set[str], int]:
    """The ``article_id`` values in a JSONL file and its number of records."""
    ids: set[str] = set()
    records = 0
    if not path.exists():
        return ids, records
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            records += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and isinstance(record.get("article_id"), str):
                ids.add(record["article_id"])
    return ids, records


def _append_line(path: Path, record: Mapping[str, Any]) -> None:
    """Append one JSON line in a single write, then flush and fsync it."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def _write_json_atomically(path: Path, data: Mapping[str, Any]) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(json.dumps(data, indent=2) + "\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


# --- command -----------------------------------------------------------------------------------------------------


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
    if not 0.0 < value <= 1.0:  # Also rejects NaN, which fails every comparison.
        raise argparse.ArgumentTypeError(f"must be in (0, 1], got {text!r}")
    return value


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--output", type=Path, required=True, help="Path of the JSONL corpus to write or resume.")
    parser.add_argument(
        "--sample-rate",
        type=_sample_rate,
        default=1.0,
        help="Keep each article with this probability, in (0, 1], chosen by a hash of the seed and title.",
    )
    parser.add_argument("--seed", type=int, default=0, help="Seed for the title hash used by --sample-rate.")
    parser.add_argument("--limit", type=_int_at_least(1), default=None, help="Stop after N agent calls in this run.")
    parser.add_argument(
        "--max-chars",
        type=_int_at_least(1),
        default=DEFAULT_MAX_CHARS,
        help="Skip articles longer than this many characters without calling the agent.",
    )
    args = parser.parse_args(argv)
    if args.output.is_dir():
        parser.error(f"--output must be a file path, not a directory: {args.output}")
    return args


def main(
    argv: Sequence[str] | None = None,
    *,
    articles: Iterable[Mapping[str, Any]] | None = None,
    agent: Any = None,
) -> int:
    args = parse_args(argv)
    output: Path = args.output
    rejected_path = _rejected_path(output)
    model = str(config.agent_model)

    output.parent.mkdir(parents=True, exist_ok=True)
    _truncate_partial_line(output)
    _truncate_partial_line(rejected_path)
    written_ids, total_records = _read_ids(output)
    rejected_ids, _ = _read_ids(rejected_path)
    done = written_ids | rejected_ids

    if articles is None:
        articles = load_articles()
    selection = SelectionStats()
    already_done = too_long = written = calls = 0
    rejected = dict.fromkeys(REJECTION_REASONS, 0)

    for row in select_articles(articles, sample_rate=args.sample_rate, seed=args.seed, stats=selection):
        article_id = row["url"]
        if article_id in done:
            already_done += 1
            continue
        # The normalized text is the article text: it is length-checked, sent in the prompt and validated against.
        text = normalize_text(row["text"])
        if len(text) > args.max_chars:
            too_long += 1
            continue
        if agent is None:
            import lang3s.ml.agent as agent_module

            agent = agent_module.get_agent(output_type=CorefAnnotation)
        calls += 1
        marked = agent.run_sync(PROMPT.format(text=text)).output.marked_text
        generated, reason = validate_annotation(text, marked)
        base = {"article_id": article_id, "title": row["title"], "url": row["url"], "model": model}
        if reason is None:
            _append_line(output, {"generated_text": generated, **base, "source": "wikinews", "genre": "news"})
            written += 1
            total_records += 1
        else:
            _append_line(rejected_path, {**base, "reason": reason, "marked_text": marked})
            rejected[reason] += 1
            logger.warning("Rejected article %s (%s): %s", article_id, row["title"], reason)
        done.add(article_id)
        if args.limit is not None and calls >= args.limit:
            break

    meta = {
        "dataset": DATASET_NAME,
        "revision": DATASET_REVISION,
        "dump_date": DUMP_DATE,
        "license": LICENSE,
        "attribution": ATTRIBUTION,
        "seed": args.seed,
        "sample_rate": args.sample_rate,
        "model": model,
        "articles": selection.articles,
        "sampled": selection.sampled,
        "duplicates": selection.duplicates,
        "already_done": already_done,
        "too_long": too_long,
        "written": written,
        "rejected": rejected,
        "total_records": total_records,
    }
    _write_json_atomically(_meta_path(output), meta)
    print(
        f"articles={selection.articles} sampled={selection.sampled} written={written} "
        f"rejected={sum(rejected.values())} already_done={already_done} too_long={too_long} -> {output}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    exit_code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # Skip interpreter shutdown: background threads left by datasets' streaming reader can hang it indefinitely.
    os._exit(exit_code)
