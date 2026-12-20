"""CLI entry point for lang3s.nlp."""

import click

from lang3s.nlp.download import download_cli


@click.group()
def cli():
    """Lang3s NLP command-line interface."""
    pass


cli.add_command(download_cli, name="download")

if __name__ == "__main__":
    cli()
