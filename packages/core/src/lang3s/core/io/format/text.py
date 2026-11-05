from collections.abc import Iterable
from pathlib import Path
from typing import override

from lang3s.core.schema import File, FileKind

from ..mime_type import detect_mime_type
from .core import FileParameters, FileReader
from .parser import parse


class TextReader(FileReader):
    """
    A file reader for reading plain-text-based files and producing File objects.
    This includes files like mardown and html.
    """

    @override
    def _read_file(
        self,
        file_path: Path,
        parameters: FileParameters,
    ) -> Iterable[File]:

        with file_path.open("r", encoding=parameters.encoding) as f:
            content = f.read()

        mime_type = detect_mime_type(
            extension=file_path.suffix,
            content=content,
            default="text/plain",
        )
        metadata = {"title": file_path.stem}

        try:
            result = parse(
                text=content,
                mime_type=mime_type,
            )
            content = result.content
            metadata.update(result.metadata)
        except NotImplementedError:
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
