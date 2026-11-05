import json
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.io.jsonlines import jsonlines_reader
from lang3s.core.schema import File

from .core import FileParameters, StructuredFileReader


class JsonReader(StructuredFileReader):
    """
    Reader for JSON files, supporting both standard JSON and JSON Lines formats.
    """

    def __init__(
        self,
        is_perline: bool = False,
    ) -> None:
        super().__init__(extensions=["json", "jsonl"])
        self.is_perline = is_perline

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        if not self.is_perline:
            with file_path.open("r", encoding=parameters.encoding) as f:
                doc = json.load(f)

                return [
                    self._create_file(
                        doc=doc,
                        path=str(file_path),
                        doc_id=str(file_path.absolute()),
                        parameters=parameters,
                    )
                ]

        for index, doc in enumerate(jsonlines_reader(file_path)):
            yield self._create_file(
                doc=doc,
                path=f"{file_path}-{index}",
                doc_id=f"{file_path.absolute()}-{index}",
                parameters=parameters,
            )
