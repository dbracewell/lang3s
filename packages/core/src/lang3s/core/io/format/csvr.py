import csv
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File

from .core import FileParameters, StructuredFileReader


class CSVReader(StructuredFileReader):
    """
    Reader for CSV files, producing File objects for each row in the CSV.
    """

    def __init__(
        self,
        delimiter: str = ",",
    ) -> None:
        super().__init__(extensions=[".csv", ".tsv"])
        self.delimiter = delimiter

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        with file_path.open("r", encoding=parameters.encoding) as f:
            reader = csv.DictReader(f, delimiter=self.delimiter)
            for index, row in enumerate(reader):
                yield self._create_file(
                    doc=row,
                    path=f"{file_path}-{index}",
                    doc_id=f"{file_path.absolute()}-{index}",
                    parameters=parameters,
                )
