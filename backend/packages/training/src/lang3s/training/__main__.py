"""CLI entry point for lang3s.training."""

import click

from lang3s.training.coref.coref_benchmark import coref_eval_cli


@click.group()
def cli() -> None:
    """Lang3s training and evaluation command-line interface."""


cli.add_command(coref_eval_cli, name="coref-eval")

if __name__ == "__main__":
    cli()
