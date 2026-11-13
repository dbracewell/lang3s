"""Native Lang3s file schema reader.

Reads serialized `File` model instances directly from JSON documents or
JSON Lines streams without re-parsing text fields.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.io.jsonlines import jsonlines_reader
from lang3s.core.schema import File

from .core import FileParameters, FileReader


class Lang3sFileReader(FileReader):
    """Reader for serialized Lang3s `File` objects stored in JSON or JSON Lines format.

    Directly deserializes documents into `File` models using Pydantic validation.
    """

    def __init__(
        self,
        is_perline: bool = False,
    ) -> None:
        """Initialize the Lang3s file reader.

        Args:
            is_perline: If True, reads as a JSON Lines (.jsonl) file with one JSON record
                per line; if False, reads as a single JSON object file.
        """
        super().__init__(extensions=[".json", ".jsonl"])
        self.is_perline = is_perline

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a JSON or JSON Lines file and validate each record into a `File` model.

        Args:
            file_path: Path to the JSON/JSONL file.
            parameters: Extraction parameters providing character encoding.

        Yields:
            Validated `File` domain objects.
        """
        if not self.is_perline:
            with file_path.open("r", encoding=parameters.encoding) as f:
                doc = json.load(f)
                yield File.model_validate(doc)
            return

        for index, doc in enumerate(jsonlines_reader(file_path, encoding=parameters.encoding)):
            yield File.model_validate(doc)
