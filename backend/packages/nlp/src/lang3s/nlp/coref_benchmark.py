"""``coref-eval``: score the coreference stage profiles on a benchmark JSON or CoNLL-2012 dataset.

Each repeatable ``--checkpoint NAME=PATH`` adds the profile ``hybrid:NAME`` (every stage) run with the ranker
``HybridCorefPipeline.load(path=PATH)`` builds for that checkpoint (version 1 or 2), so rankers can be compared side by
side, for example the story 129 and story 130 checkpoints.
"""

from __future__ import annotations

import json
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
from lang3s.nlp.pipeline.coref.eval.conll_metrics import CorefMetrics, Score
from lang3s.nlp.pipeline.coref.eval.coref_eval import ComparisonReport
from lang3s.nlp.pipeline.coref.hybrid import HybridCorefPipeline
from lang3s.nlp.pipeline.coref.sieve_fastcoref import FCOREF_MODEL, LINGMESS_MODEL, FastCorefBackend
from lang3s.nlp.schema import Document

__all__ = ["coref_eval_cli"]

BASELINE_PROFILE = "sieve+hobbs"
HYBRID_PROFILE = "hybrid"
RANKER_CHECKPOINT = "coref.pt"
CHECKPOINT_PREFIX = "hybrid:"
NEURAL_BACKENDS: dict[str, str | None] = {
    "f-coref": FCOREF_MODEL,
    "lingmess": LINGMESS_MODEL,
    "none": None,
}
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


def _score_dict(score: Score) -> dict[str, float]:
    return {"precision": score.precision, "recall": score.recall, "f1": score.f1}


def _metrics_dict(metrics: CorefMetrics) -> dict[str, object]:
    return {
        "muc": _score_dict(metrics.muc),
        "b3": _score_dict(metrics.b_cubed),
        "ceaf_e": _score_dict(metrics.ceaf_e),
        "conll_f1": metrics.conll_f1,
    }


def _build_json_report(
    runs: dict[str, ProfileRun],
    trap_counts: dict[str, int],
    timings: dict[str, float],
) -> dict[str, object]:
    baseline = BASELINE_PROFILE if BASELINE_PROFILE in runs else None
    baseline_f1 = runs[baseline].evaluation.metrics.conll_f1 if baseline is not None else None
    profiles_payload: dict[str, object] = {}
    for name, run in runs.items():
        metrics = run.evaluation.metrics
        profiles_payload[name] = {
            **_metrics_dict(metrics),
            "delta_conll_f1": None if baseline_f1 is None else metrics.conll_f1 - baseline_f1,
            "trap_violations": trap_counts[name],
            "elapsed_seconds": timings[name],
            "by_phenomenon": {
                phenomenon: _metrics_dict(p_metrics)
                for phenomenon, p_metrics in run.evaluation.by_phenomenon.items()
            },
        }
    return {"baseline": baseline, "profiles": profiles_payload}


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
@click.option(
    "--neural",
    "neural_backends",
    multiple=True,
    type=click.Choice(list(NEURAL_BACKENDS)),
    help="Pluggable fastcoref backend to run as profile 'hybrid:BACKEND' (repeatable).",
)
@click.option(
    "--json-out",
    "json_out",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Write structured JSON ablation metrics, deltas, trap counts, and timings to PATH.",
)
@click.option("--top", default=5, show_default=True, type=click.IntRange(min=0), help="Error clusters to list.")
@click.option(
    "--parse-only",
    is_flag=True,
    help="Keep spaCy-only parsing; skip embedding, heavy tagger and NER.",
)
def coref_eval_cli(
    dataset: Path,
    profiles: tuple[str, ...],
    checkpoints: tuple[str, ...],
    neural_backends: tuple[str, ...],
    json_out: Path | None,
    top: int,
    parse_only: bool,
) -> None:
    """Print the CoNLL F1 table and the top false-merge and false-split clusters of each coreference profile."""
    click.echo(f"Annotation mode: {'parse-only' if parse_only else 'production'}")
    rankers = _parse_checkpoints(checkpoints)
    selected_neural = [name for name in dict.fromkeys(neural_backends) if NEURAL_BACKENDS[name] is not None]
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
    if not names and not rankers and not selected_neural:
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
    for backend_name in selected_neural:
        model_name = NEURAL_BACKENDS[backend_name]
        assert model_name is not None
        try:
            backend = FastCorefBackend.load(model_name=model_name)
        except ImportError as error:
            raise click.ClickException(str(error)) from error
        profile = f"{CHECKPOINT_PREFIX}{backend_name}"
        runs |= run_profiles(docs, {profile: PROFILES[HYBRID_PROFILE]}, neural_backend=backend)

    trap_counts = {
        name: sum(len(trap_violations(gold, predicted)) for gold, predicted in zip(docs, run.documents, strict=True))
        for name, run in runs.items()
    }
    timings = {name: run.elapsed_seconds for name, run in runs.items()}

    report = ComparisonReport(profiles={name: run.evaluation for name, run in runs.items()})
    click.echo(report.format_table(baseline=BASELINE_PROFILE, trap_counts=trap_counts, timings=timings))
    click.echo()
    click.echo(report.format_phenomenon_table())
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = _build_json_report(runs, trap_counts, timings)
        json_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    for name, run in runs.items():
        violations = trap_counts[name]
        click.echo()
        click.echo(f"Profile '{name}': {violations} trap violations")
        _echo_errors("False merges", _errors(false_merges, docs, run), top)
        _echo_errors("False splits", _errors(false_splits, docs, run), top)
