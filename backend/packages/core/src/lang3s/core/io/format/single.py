"""Single-file reader for text and binary documents.

Reads each file from disk as one unparsed `File`. The MIME type is either fixed by the
reader (`target_mime_type`) or detected from the file. Text-based files are decoded
using the configured character encoding, and binary files are Base64-encoded.
"""

import base64
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File

from ..mime_type import detect_mime_type, is_text_mime_type
from .core import FileParameters, FileReader


class SingleFileReader(FileReader):
    """File reader that turns each file into one unparsed `File` object.

    Uses `target_mime_type` when it is set. Otherwise detects the MIME type from the file
    extension and content magic bytes. Preserves plain text for text-based files and
    Base64-encodes binary files.
    """

    def __init__(
        self,
        extensions: list[str],
        target_mime_type: str | None = None,
    ) -> None:
        """Initialize the reader with its file extensions and optional fixed MIME type.

        Args:
            extensions: File extensions this reader accepts (e.g. `['.html', '.htm']`).
            target_mime_type: MIME type assigned to every file read. When set, files whose
                extension is not in `extensions` are rejected. When `None`, the MIME type
                is detected per file and any extension is accepted for direct file paths.
        """
        super().__init__(extensions)
        self.target_mime_type = target_mime_type

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a single file and return a single-element list with an unparsed `File` instance.

        Args:
            file_path: Path to the target file.
            parameters: Extraction parameters providing character encoding.

        Returns:
            A list containing the unparsed `File` instance.

        Raises:
            ValueError: If `target_mime_type` is set and the file extension is not one
                of this reader's `extensions`.
        """
        if self.target_mime_type is not None and file_path.suffix.lower() not in self.extensions:
            raise ValueError(
                f"Unsupported file extension '{file_path.suffix}' for {self.target_mime_type}; "
                f"expected one of {self.extensions}"
            )
        raw_bytes = file_path.read_bytes()
        mime_type = self.target_mime_type
        if mime_type is None:
            mime_type = detect_mime_type(
                extension=file_path.suffix,
                content=raw_bytes,
                default=parameters.mime_type,
            )

        if is_text_mime_type(mime_type):
            content = raw_bytes.decode(parameters.encoding)
        else:
            content = base64.b64encode(raw_bytes).decode("ascii")

        return [
            File(
                path=str(file_path),
                content=content,
                mime_type=mime_type,
                doc_id=str(file_path.absolute()),
                metadata={"title": file_path.stem},
            )
        ]
