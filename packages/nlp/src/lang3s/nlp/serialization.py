"""High-performance document streaming serialization using MessagePack.

Provides binary serialization and deserialization routines to write and read
consecutive `Document` models to and from disk efficiently.
"""

from collections.abc import Iterable

import msgpack

from .schema import Document


def serialize(docs: Iterable[Document], file: str) -> None:
    """Stream and serialize an iterable sequence of `Document` instances to a MessagePack binary file.

    Encodes each document into binary MessagePack objects using `Document.model_dump()`.

    Args:
        docs: Iterable of `Document` objects to serialize.
        file: Destination filesystem path or filename.
    """
    with open(file, "wb") as writer:
        for doc in docs:
            msgpack.pack(doc.model_dump(), writer, use_bin_type=True)


def deserialize(file: str) -> Iterable[Document]:
    """Lazily deserialize and yield `Document` instances from a MessagePack binary stream.

    Streams and validates records one by one via `Document.model_validate()`.

    Args:
        file: Source filesystem path or filename to read.

    Yields:
        Validated `Document` objects.
    """
    with open(file, "rb") as reader:
        unpacker = msgpack.Unpacker(reader, raw=False, use_list=False)
        for obj in unpacker:
            yield Document.model_validate(obj)
