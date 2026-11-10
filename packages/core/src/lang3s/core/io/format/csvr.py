"""CSV and TSV document reader.

Reads delimiter-separated value files (CSV, TSV), mapping each row into
a standardized `File` object using configurable column names.
"""

import csv
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File

from .core import FileParameters, StructuredFileReader


class CSVReader(StructuredFileReader):
    """File reader for CSV and TSV tabular files.

    Processes files line-by-line using `csv.DictReader`, mapping each row
    into an independent `File` instance.
    """

    def __init__(
        self,
        delimiter: str = ",",
    ) -> None:
        """Initialize the CSV reader with the specified column delimiter.

        Args:
            delimiter: Column separator character (e.g. `","` for CSV, `"\t"` for TSV).
        """
        super().__init__(extensions=[".csv", ".tsv"])
        self.delimiter = delimiter

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a CSV/TSV file and yield a `File` object for every row.

        Args:
            file_path: Path to the CSV or TSV file.
            parameters: Reader configuration defining content column, title column, etc.

        Yields:
            `File` objects corresponding to each row in the CSV file.
        """
        with file_path.open("r", encoding=parameters.encoding) as f:
            reader = csv.DictReader(f, delimiter=self.delimiter)
            for index, row in enumerate(reader):
                yield self._create_file(
                    doc=row,
                    path=f"{file_path}-{index}",
                    doc_id=f"{file_path.absolute()}-{index}",
                    parameters=parameters,
                )
