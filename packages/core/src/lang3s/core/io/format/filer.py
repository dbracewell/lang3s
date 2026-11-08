import json
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.io.jsonlines import jsonlines_reader
from lang3s.core.schema import File

from .core import FileParameters, FileReader


class Lang3sFileReader(FileReader):
    """
    Reader for Lang3s files, supporting both standard JSON and JSON Lines formats.
    """

    def __init__(
        self,
        is_perline: bool = False,
    ) -> None:
        super().__init__(extensions=[".json", ".jsonl"])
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
                yield File.model_validate(doc)
            return

        for index, doc in enumerate(jsonlines_reader(file_path)):
            yield File.model_validate(doc)
