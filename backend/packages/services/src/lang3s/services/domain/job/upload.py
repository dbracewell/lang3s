"""Read uploaded annotation files into ``File`` records and batch them for ``JobRepository.annotate``.

Uploads are streamed under short generated names into a temporary directory that is removed before the request ends,
read with the chosen ``FileFormat`` reader, and rewritten so that records carry the uploaded base name instead of the
server's temporary path. Errors name the uploaded file but never include its content.
"""

import csv
import re
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePath
from typing import Any, BinaryIO

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from lang3s.core.io.format import FileFormat, file_format_catalog
from lang3s.core.io.format.core import FileParameters
from lang3s.core.schema import MAX_ANNOTATE_FILES_PER_REQUEST, MAX_ANNOTATE_TOTAL_CHARS, MAX_DOC_ID_LENGTH, File
from lang3s.services.common.exceptions import BadDataException, PayloadTooLargeException

_CHUNK_SIZE = 1024 * 1024
_SEPARATORS = re.compile(r"[/\\]")
_SINGLE_FILE_FORMATS = frozenset({FileFormat.TEXT, FileFormat.MARKDOWN, FileFormat.HTML})


def upload_base_name(filename: str | None) -> str:
    """Return the part of a client file name after its last ``/`` or ``\\``.

    Raises:
        BadDataException: If the base name is empty, ``.``, ``..`` or contains a NUL character.
    """
    name = _SEPARATORS.split(filename or "")[-1]
    if name in ("", ".", "..") or "\x00" in name:
        raise BadDataException("Every uploaded file needs a valid file name")
    return name


def _upload_names(uploads: Sequence[UploadFile], file_format: FileFormat) -> list[str]:
    """Validate the base names of ``uploads``: unique and with an extension the format's reader accepts."""
    extensions = next(info.extensions for info in file_format_catalog() if info.format == file_format)
    names: list[str] = []
    for upload in uploads:
        name = upload_base_name(upload.filename)
        if name in names:
            raise BadDataException(f"More than one uploaded file is named '{name}'")
        if Path(name).suffix.lower() not in extensions:
            raise BadDataException(
                f"File '{name}' does not have a {file_format.value} extension ({', '.join(extensions)})"
            )
        names.append(name)
    return names


def _rewrite(value: Any, temp_path: str, name: str) -> Any:
    """Replace a leading ``temp_path`` in a string value with the uploaded file's base name."""
    if isinstance(value, str) and value.startswith(temp_path):
        return name + value[len(temp_path) :]
    return value


def _read_upload(path: Path, name: str, file_format: FileFormat, parameters: FileParameters) -> list[File]:
    """Read one saved upload and return its records with the temporary path replaced by ``name``."""
    temp_path = str(path)
    try:
        records: list[File] = []
        for record in file_format.reader()(path, parameters):
            doc_id = _rewrite(record.doc_id, temp_path, name)
            if isinstance(doc_id, str) and len(doc_id) > MAX_DOC_ID_LENGTH:
                raise BadDataException(
                    f"File '{name}' has a name too long for a document id of at most {MAX_DOC_ID_LENGTH} characters"
                )
            metadata = {key: _rewrite(v, temp_path, name) for key, v in record.metadata.items()}
            if file_format in _SINGLE_FILE_FORMATS:
                # The reader titles the document with the temporary file's stem, so use the uploaded name's stem.
                metadata["title"] = PurePath(name).stem
            records.append(
                File.model_validate(
                    {
                        "content": record.content,
                        "path": _rewrite(record.path, temp_path, name),
                        "doc_id": doc_id,
                        "mime_type": record.mime_type,
                        "metadata": metadata,
                    }
                )
            )
    except (ValueError, LookupError, csv.Error):
        # ValueError covers UnicodeDecodeError, json.JSONDecodeError, jsonlines errors and pydantic ValidationError.
        # The reader's message may quote file content or the temporary path, so it is never passed on.
        raise BadDataException(f"Could not read file '{name}'") from None
    for record in records:
        if len(record.content) > MAX_ANNOTATE_TOTAL_CHARS:
            raise BadDataException(
                f"File '{name}' has a document longer than {MAX_ANNOTATE_TOTAL_CHARS} characters"
            )
    return records


def _save_upload(source: BinaryIO, path: Path, total: int, max_bytes: int) -> int:
    """Copy ``source`` to ``path`` in chunks and return the running byte ``total`` of all uploads.

    Raises:
        PayloadTooLargeException: If the running total goes over ``max_bytes``.
    """
    with path.open("wb") as out:
        while chunk := source.read(_CHUNK_SIZE):
            total += len(chunk)
            if total > max_bytes:
                raise PayloadTooLargeException(f"The uploaded files are larger than {max_bytes} bytes")
            out.write(chunk)
    return total


def _save_and_read(
    sources: Sequence[BinaryIO],
    names: Sequence[str],
    file_format: FileFormat,
    parameters: FileParameters,
    max_bytes: int,
) -> list[File]:
    """Save every upload under a short generated name in a temporary directory, read it and delete the directory.

    The generated name keeps the upload's (lowercased) extension so extension-based readers still accept it, and keeps
    long client names off the file system so they cannot fail with an ``OSError``.
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir).absolute()
        paths: list[Path] = []
        total = 0
        for index, (source, name) in enumerate(zip(sources, names)):
            path = root / f"upload-{index}{PurePath(name).suffix.lower()}"
            total = _save_upload(source, path, total, max_bytes)
            paths.append(path)
        return [
            record for path, name in zip(paths, names) for record in _read_upload(path, name, file_format, parameters)
        ]


async def read_uploads(
    uploads: Sequence[UploadFile],
    file_format: FileFormat,
    parameters: FileParameters,
    max_bytes: int,
) -> list[File]:
    """Save ``uploads`` to a temporary directory, read every record and delete the directory.

    Saving, reading and cleanup are blocking file work, so they run in a worker thread.

    Raises:
        BadDataException: If there are no uploads, a name is invalid or duplicated, an extension does not match the
            format, a file cannot be read, a record is too long, a name is too long for a document id, or no records
            are found.
        PayloadTooLargeException: If the uploads together are larger than ``max_bytes``.
    """
    if not uploads:
        raise BadDataException("At least one file is required")
    names = _upload_names(uploads, file_format)
    for upload in uploads:
        await upload.seek(0)
    sources = [upload.file for upload in uploads]
    records = await run_in_threadpool(_save_and_read, sources, names, file_format, parameters, max_bytes)
    if not records:
        raise BadDataException("The uploaded files contain no documents")
    return records


def batch_records(records: Sequence[File]) -> Iterator[list[File]]:
    """Split ``records`` into batches within ``JobAnnotateRequest``'s file count and character limits."""
    batch: list[File] = []
    chars = 0
    for record in records:
        size = len(record.content)
        if batch and (len(batch) >= MAX_ANNOTATE_FILES_PER_REQUEST or chars + size > MAX_ANNOTATE_TOTAL_CHARS):
            yield batch
            batch, chars = [], 0
        batch.append(record)
        chars += size
    if batch:
        yield batch
