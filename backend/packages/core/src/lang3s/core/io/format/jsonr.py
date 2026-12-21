"""Generic JSON and JSON Lines structured file reader.

Parses arbitrary JSON objects or line-delimited JSON streams, mapping fields
into normalized `File` instances using configured `FileParameters`.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.io.jsonlines import jsonlines_reader
from lang3s.core.schema import File

from .core import FileParameters, StructuredFileReader


class JsonReader(StructuredFileReader):
    """Reader for arbitrary JSON and JSON Lines files.

    Extracts content and metadata from arbitrary JSON structures using key mappings
    defined in `FileParameters`.
    """

    def __init__(
        self,
        is_perline: bool = False,
    ) -> None:
        """Initialize the JSON reader.

        Args:
            is_perline: If True, reads as JSON Lines (one JSON object per line);
                if False, parses the file as a single top-level JSON document.
        """
        super().__init__(extensions=[".json", ".jsonl"])
        self.is_perline = is_perline

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a JSON or JSON Lines file and produce `File` objects.

        Args:
            file_path: Path to the target JSON or JSON Lines file.
            parameters: Extraction parameters defining content, title, and metadata keys.

        Yields:
            `File` objects extracted and parsed from the JSON records.
        """
        if not self.is_perline:
            with file_path.open("r", encoding=parameters.encoding) as f:
                data = json.load(f)

            if isinstance(data, list):
                for index, doc in enumerate(data):
                    if not isinstance(doc, dict):
                        raise ValueError(
                            f"Expected JSON object at index {index} in {file_path}, got {type(doc).__name__}"
                        )
                    yield self._create_file(
                        doc=doc,
                        path=f"{file_path}-{index}",
                        doc_id=f"{file_path.absolute()}-{index}",
                        parameters=parameters,
                    )
            elif isinstance(data, dict):
                yield self._create_file(
                    doc=data,
                    path=str(file_path),
                    doc_id=str(file_path.absolute()),
                    parameters=parameters,
                )
            else:
                raise ValueError(f"Expected JSON object or array in {file_path}, got {type(data).__name__}")
            return

        for index, doc in enumerate(jsonlines_reader(file_path, encoding=parameters.encoding)):
            if not isinstance(doc, dict):
                raise ValueError(f"Expected JSON object on line {index + 1} in {file_path}, got {type(doc).__name__}")
            yield self._create_file(
                doc=doc,
                path=f"{file_path}-{index}",
                doc_id=f"{file_path.absolute()}-{index}",
                parameters=parameters,
            )
