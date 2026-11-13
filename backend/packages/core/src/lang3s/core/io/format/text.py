"""Plain text and markup document reader.

Reads individual text files (e.g. `.txt`, `.md`, `.html`), automatically detects
their MIME type, parses structured elements via `io.format.parser.parse`, and constructs
a normalized `File` object.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File, FileKind

from ..mime_type import detect_mime_type
from .core import FileParameters, FileReader
from .parser import parse


class TextReader(FileReader):
    """File reader for unstructured text files including Plain Text, Markdown, and HTML.

    Detects the document MIME type from file extension and content, parses and normalizes
    text, extracts hyperlinks and titles, and produces a `File` object.
    """

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:
        """Read a single text file and return a single-element list with a `File` instance.

        Args:
            file_path: Path to the text, markdown, or HTML file.
            parameters: Extraction parameters providing character encoding.

        Returns:
            A list containing the parsed and normalized `File` instance.
        """
        # Read the file content with the configured character encoding
        with file_path.open("r", encoding=parameters.encoding) as f:
            content = f.read()

        # Infer MIME type based on file extension and content sniff
        mime_type = detect_mime_type(
            extension=file_path.suffix,
            content=content,
            default="text/plain",
        )
        metadata = {"title": file_path.stem}

        # Parse text if a parser is available for this MIME type (e.g. Markdown, HTML)
        try:
            result = parse(
                text=content,
                mime_type=mime_type,
            )
            content = result.content
            metadata.update(result.metadata)
        except NotImplementedError:
            # Fall back to unparsed raw content if no specific MIME parser is implemented
            pass

        return [
            File(
                path=str(file_path),
                content=content,
                kind=FileKind.Text,
                doc_id=str(file_path.absolute()),
                metadata=metadata,
            )
        ]
