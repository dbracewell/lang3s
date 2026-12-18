"""CLI entry point for lang3s.nlp."""

import click

from lang3s.nlp.coref_benchmark import coref_eval_cli
from lang3s.nlp.download import download_cli


@click.group()
def cli():
    """Lang3s NLP command-line interface."""
    pass


cli.add_command(download_cli, name="download")
cli.add_command(coref_eval_cli, name="coref-eval")

if __name__ == "__main__":
    cli()
