"""``coref-eval``: score the coreference stage profiles on a benchmark JSON or CoNLL-2012 dataset."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import click

from lang3s.core import config
from lang3s.nlp.pipeline.coref import (
    PROFILES,
    BenchmarkDocument,
    ComparisonReport,
    ErrorCluster,
    HybridCorefPipeline,
    ProfileRun,
    false_merges,
    false_splits,
    load_dataset,
    run_profiles,
    trap_violations,
)
from lang3s.nlp.schema import Document

__all__ = ["coref_eval_cli"]

HYBRID_PROFILE = "hybrid"
RANKER_CHECKPOINT = "coref.pt"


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
@click.option("--top", default=5, show_default=True, type=click.IntRange(min=0), help="Error clusters to list.")
def coref_eval_cli(dataset: Path, profiles: tuple[str, ...], top: int) -> None:
    """Print the CoNLL F1 table and the top false-merge and false-split clusters of each coreference profile."""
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
        else:
            click.echo(f"Skipping profile '{HYBRID_PROFILE}': no {RANKER_CHECKPOINT} at {checkpoint}")
            names.remove(HYBRID_PROFILE)
    if not names:
        raise click.ClickException("No profile to run.")

    runs = run_profiles(docs, {name: PROFILES[name] for name in names}, ranker=ranker)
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
