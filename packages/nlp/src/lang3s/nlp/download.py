"""Model download utility and CLI for Lang3s NLP."""

from collections.abc import Sequence

import click
import spacy.cli
from gliner import GLiNER

from lang3s.core import config
from lang3s.core.logger import get_logger
from lang3s.nlp.pipeline.spacy import SPACY_MODELS

logger = get_logger("download")


def download_models(
    languages: Sequence[str] | None = None,
    ner: bool = True,
    ner_model: str | None = None,
) -> None:
    """Pre-downloads SpaCy language models and GLiNER NER models to local storage.

    Args:
        languages: Language codes to download (e.g. ['en', 'es']). Defaults to ['en'].
        ner: Whether to download the GLiNER NER model. Defaults to True.
        ner_model: Specific GLiNER model repo ID to download. Defaults to config.ner_model.
    """
    target_languages = list(languages) if languages else ["en"]
    if "all" in target_languages:
        target_languages = list(SPACY_MODELS.keys())

    for lang in target_languages:
        model_name = SPACY_MODELS.get(lang)
        if model_name:
            print(f"Downloading SpaCy model '{model_name}' for language '{lang}'...")
            try:
                spacy.cli.download(model_name)
                print(f"SpaCy model '{model_name}' downloaded successfully.")
            except Exception as e:
                logger.error("Failed to download SpaCy model '%s': %s", model_name, e)
                raise
        else:
            print(f"Warning: No predefined SpaCy model for language code '{lang}'.")

    if ner:
        target_ner_model = ner_model or config.ner_model
        print(f"Downloading GLiNER model '{target_ner_model}'...")
        try:
            GLiNER.from_pretrained(target_ner_model, local_files_only=False)
            print("GLiNER model downloaded successfully.")
        except Exception as e:
            logger.error("Failed to download GLiNER model '%s': %s", target_ner_model, e)
            raise

    print("All requested models downloaded successfully.")


@click.command("download")
@click.option(
    "--languages",
    "-l",
    default="en",
    help="Comma-separated language codes for SpaCy models (e.g. 'en', 'es', 'ja', or 'all'). Default: 'en'.",
)
@click.option(
    "--ner/--no-ner",
    default=True,
    help="Whether to download the GLiNER NER model. Default: True.",
)
@click.option(
    "--ner-model",
    default=None,
    help="Specific GLiNER model repo ID to download (defaults to config.ner_model).",
)
def download_cli(languages: str, ner: bool, ner_model: str | None) -> None:
    """Download required NLP models (SpaCy models, GLiNER NER model)."""
    lang_list = [lang.strip() for lang in languages.split(",") if lang.strip()]
    download_models(languages=lang_list, ner=ner, ner_model=ner_model)


if __name__ == "__main__":
    download_cli()
