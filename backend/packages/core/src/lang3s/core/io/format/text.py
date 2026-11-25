"""Raw file reader for text and binary documents.

Reads files from disk, detects their MIME type, decodes text-based files using the
configured character encoding, and Base64-encodes binary files without parsing.
"""

import base64
from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File

from ..mime_type import detect_mime_type, is_text_mime_type
from .core import FileParameters, FileReader


class TextReader(FileReader):
    """File reader that produces unparsed `File` objects with detected `mime_type`.

    Detects the document MIME type from file extension and content magic bytes,
    preserves plain text for text-based files, and Base64-encodes binary files.
    """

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
        """
        raw_bytes = file_path.read_bytes()
        mime_type = detect_mime_type(
            extension=file_path.suffix,
            content=raw_bytes,
            default="text/plain",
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
