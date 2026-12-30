"""CLI entry point for lang3s.training."""

from __future__ import annotations

import importlib

import click

from lang3s.training.coref.coref_benchmark import coref_eval_cli
from lang3s.training.event.build_verb_ontology import build_verb_ontology_cli

_LAZY_SUBCOMMANDS: dict[str, tuple[str, str]] = {
    "embedding-build-data": ("lang3s.training.embedding.build_data", "embedding_build_data_cli"),
    "embedding-compare": ("lang3s.training.embedding.compare", "embedding_compare_cli"),
    "embedding-train": ("lang3s.training.embedding.train", "embedding_train_cli"),
    "event-distill-llm": ("lang3s.training.event.distill_llm", "event_distill_llm_cli"),
    "event-eval-e2e": ("lang3s.training.event.eval_end_to_end", "event_eval_e2e_cli"),
    "event-trigger-train": ("lang3s.training.event.train_trigger_classifier", "event_trigger_train_cli"),
    "phrase-chunk-build-data": ("lang3s.training.phrase_chunk.build_data", "phrase_chunk_build_data_cli"),
    "phrase-chunk-compare": ("lang3s.training.phrase_chunk.compare", "phrase_chunk_compare_cli"),
    "phrase-chunk-label-data": ("lang3s.training.phrase_chunk.label_data", "phrase_chunk_label_data_cli"),
    "phrase-chunk-train": ("lang3s.training.phrase_chunk.train", "phrase_chunk_train_cli"),
}


class _LazyGroup(click.Group):
    """Click group that registers lightweight commands eagerly and heavy ML commands lazily."""

    def list_commands(self, ctx: click.Context) -> list[str]:
        return sorted(set(super().list_commands(ctx)) | set(_LAZY_SUBCOMMANDS))

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        cmd = super().get_command(ctx, cmd_name)
        if cmd is not None:
            return cmd
        target = _LAZY_SUBCOMMANDS.get(cmd_name)
        if target is None:
            return None
        module_name, attr_name = target
        module = importlib.import_module(module_name)
        return getattr(module, attr_name)


@click.group(cls=_LazyGroup)
def cli() -> None:
    """Lang3s training and evaluation command-line interface."""


cli.add_command(coref_eval_cli, name="coref-eval")
cli.add_command(build_verb_ontology_cli, name="build-verb-ontology")

if __name__ == "__main__":
    cli()
