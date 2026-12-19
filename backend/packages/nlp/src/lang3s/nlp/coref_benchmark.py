"""``coref-eval``: score the coreference stage profiles on a benchmark JSON or CoNLL-2012 dataset.

Each repeatable ``--checkpoint NAME=PATH`` adds the profile ``hybrid:NAME`` (every stage) run with the ranker
``HybridCorefPipeline.load(path=PATH)`` builds for that checkpoint (version 1 or 2), so rankers can be compared side by
side, for example the story 129 and story 130 checkpoints.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import click

from lang3s.core import config
from lang3s.core.extra.itertools import batch_iterable
from lang3s.nlp.pipeline.core import annotate_parsed, pre_coref_steps
from lang3s.nlp.pipeline.coref.eval.benchmark import (
    PROFILES,
    BenchmarkDocument,
    ErrorCluster,
    ProfileRun,
    false_merges,
    false_splits,
    load_dataset,
    run_profiles,
    trap_violations,
)
from lang3s.nlp.pipeline.coref.eval.coref_eval import ComparisonReport
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.schema import Document

__all__ = ["coref_eval_cli"]

HYBRID_PROFILE = "hybrid"
RANKER_CHECKPOINT = "coref.pt"
CHECKPOINT_PREFIX = "hybrid:"
# Matches production's batch size.
ANNOTATION_BATCH_SIZE = 100


def _parse_checkpoints(values: Sequence[str]) -> dict[str, Path]:
    """Map each ``NAME=PATH`` value to its existing checkpoint file, in option order.

    Raises:
        click.ClickException: If a value has no ``=``, an empty name or path, a duplicate name, or a missing file.
    """
    checkpoints: dict[str, Path] = {}
    for value in values:
        name, sep, raw_path = value.partition("=")
        name = name.strip()
        if not sep or not name or not raw_path:
            raise click.ClickException(f"Invalid --checkpoint {value!r}: expected NAME=PATH")
        if name in checkpoints:
            raise click.ClickException(f"Duplicate --checkpoint name {name!r}")
        path = Path(raw_path)
        if not path.is_file():
            raise click.ClickException(f"Checkpoint {name!r} not found: {path}")
        checkpoints[name] = path
    return checkpoints


def _note_missing_threshold(profile: str, ranker: object | None) -> None:
    """Say that ``profile`` runs without its neural stage when its checkpoint loads no ranker (null threshold)."""
    if ranker is None:
        click.echo(f"Profile '{profile}': ranker has no merge threshold; neural stage not run")


def _errors(
    find: Callable[[BenchmarkDocument, Document], list[ErrorCluster]],
    docs: Sequence[BenchmarkDocument],
    run: ProfileRun,
) -> list[ErrorCluster]:
    """Every document's error clusters, most entities first, then most mentions (stable across documents)."""
    errors = [error for gold, predicted in zip(docs, run.documents, strict=True) for error in find(gold, predicted)]
    return sorted(errors, key=lambda e: (-e.entities, -len(e.mentions)))


def _echo_errors(title: str, errors: list[ErrorCluster], top: int) -> None:
    click.echo(f"{title} (top {min(top, len(errors))} of {len(errors)}):")
    for error in errors[:top]:
        mentions = " | ".join(repr(m) for m in error.mentions)
        click.echo(f"  [{error.document}] {error.entities} entities: {mentions}")


@click.command()
@click.option(
    "--dataset",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Benchmark JSON file or CoNLL-2012 .v4_gold_conll file.",
)
@click.option(
    "--profile",
    "profiles",
    multiple=True,
    type=click.Choice(list(PROFILES)),
    help="Stage profile to run (repeatable). Defaults to every profile.",
)
@click.option(
    "--checkpoint",
    "checkpoints",
    multiple=True,
    metavar="NAME=PATH",
    help="Ranker checkpoint to run as profile 'hybrid:NAME' (repeatable).",
)
@click.option("--top", default=5, show_default=True, type=click.IntRange(min=0), help="Error clusters to list.")
@click.option(
    "--parse-only",
    is_flag=True,
    help="Keep spaCy-only parsing; skip embedding, heavy tagger and NER.",
)
def coref_eval_cli(
    dataset: Path, profiles: tuple[str, ...], checkpoints: tuple[str, ...], top: int, parse_only: bool
) -> None:
    """Print the CoNLL F1 table and the top false-merge and false-split clusters of each coreference profile."""
    click.echo(f"Annotation mode: {'parse-only' if parse_only else 'production'}")
    rankers = _parse_checkpoints(checkpoints)
    try:
        docs = load_dataset(dataset)
    except ValueError as error:
        raise click.ClickException(f"Cannot load dataset {dataset.name}: {error}") from error

    names = list(dict.fromkeys(profiles or PROFILES))
    ranker = None
    if HYBRID_PROFILE in names:
        checkpoint = config.models_dir / RANKER_CHECKPOINT
        if checkpoint.exists():
            ranker = HybridCorefPipeline.load().ranker
            _note_missing_threshold(HYBRID_PROFILE, ranker)
        else:
            click.echo(f"Skipping profile '{HYBRID_PROFILE}': no {RANKER_CHECKPOINT} at {checkpoint}")
            names.remove(HYBRID_PROFILE)
    if not names and not rankers:
        raise click.ClickException("No profile to run.")

    if not parse_only:
        steps = pre_coref_steps()
        for batch in batch_iterable((doc.document for doc in docs), ANNOTATION_BATCH_SIZE):
            annotate_parsed(batch, steps)

    runs = run_profiles(docs, {name: PROFILES[name] for name in names}, ranker=ranker) if names else {}
    for name, path in rankers.items():
        checkpoint_ranker = HybridCorefPipeline.load(path=path).ranker
        profile = f"{CHECKPOINT_PREFIX}{name}"
        _note_missing_threshold(profile, checkpoint_ranker)
        runs |= run_profiles(docs, {profile: PROFILES[HYBRID_PROFILE]}, ranker=checkpoint_ranker)
    report = ComparisonReport(profiles={name: run.evaluation for name, run in runs.items()})
    click.echo(report.format_table())
    click.echo()
    click.echo(report.format_phenomenon_table())
    for name, run in runs.items():
        violations = sum(
            len(trap_violations(gold, predicted)) for gold, predicted in zip(docs, run.documents, strict=True)
        )
        click.echo()
        click.echo(f"Profile '{name}': {violations} trap violations")
        _echo_errors("False merges", _errors(false_merges, docs, run), top)
        _echo_errors("False splits", _errors(false_splits, docs, run), top)
