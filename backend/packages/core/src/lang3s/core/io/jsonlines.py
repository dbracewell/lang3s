"""JSON Lines (JSONL) reading and writing streaming utilities.

Wraps the `jsonlines` library to provide generator-based reading and
context-managed writing for line-delimited JSON files.
"""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import jsonlines
from jsonlines import Writer


def jsonlines_reader(file: str | Path, encoding: str = "utf-8") -> Generator[Any, Any, Any]:
    """Yield parsed JSON records sequentially from a JSON Lines (.jsonl) file.

    Streams records one by one without loading the entire file into memory.

    Args:
        file: Path or string filename of the JSON Lines file to read.
        encoding: Character encoding used to open the file.

    Yields:
        Parsed JSON objects (dictionaries, lists, or primitives) for each line.
    """
    with open(file, mode="r", encoding=encoding) as f:
        reader = jsonlines.Reader(f)
        for doc in reader:
            yield doc


@contextmanager
def jsonlines_writer(file: str | Path) -> Generator[Writer, Any, Any]:
    """Context manager that opens a JSON Lines (.jsonl) writer for writing records.

    Overwrites the destination file if it already exists. Flushes and closes cleanly on exit.

    Args:
        file: Destination path or string filename to create or truncate.

    Yields:
        A `jsonlines.Writer` instance configured for writing records.
    """
    with jsonlines.open(file, mode="w") as writer:
        yield writer
