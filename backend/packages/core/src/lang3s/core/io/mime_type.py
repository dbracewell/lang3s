"""MIME type resolution and file extension mapping.

Maintains a dictionary of common file extensions mapped to their standard MIME types,
and provides fallback detection using content magic bytes via the `filetype` library.
"""

import filetype

# Comprehensive mapping of standard file extensions to standardized MIME media types.
common_mime_types: dict[str, str] = {
    "3g2": "video/3gpp2",
    "3gp": "video/3gpp",
    "7z": "application/x-7z-compressed",
    "aac": "audio/aac",
    "abw": "application/x-abiword",
    "ai": "application/postscript",
    "apng": "image/apng",
    "arc": "application/x-freearc",
    "avi": "video/x-msvideo",
    "avif": "image/avif",
    "azw": "application/vnd.amazon.ebook",
    "bat": "application/x-msdos-program",
    "bin": "application/octet-stream",
    "bmp": "image/bmp",
    "bz": "application/x-bzip",
    "bz2": "application/x-bzip2",
    "cab": "application/vnd.ms-cab-compressed",
    "csh": "application/x-csh",
    "css": "text/css",
    "csv": "text/csv",
    "deb": "application/vnd.debian.binary-package",
    "dll": "application/octet-stream",
    "dmg": "application/x-apple-diskimage",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "eot": "application/vnd.ms-fontobject",
    "eps": "application/postscript",
    "epub": "application/epub+zip",
    "exe": "application/vnd.microsoft.portable-executable",
    "flac": "audio/flac",
    "flv": "video/x-flv",
    "gif": "image/gif",
    "gz": "application/gzip",
    "htm": "text/html",
    "html": "text/html",
    "ico": "image/vnd.microsoft.icon",
    "ics": "text/calendar",
    "iso": "application/x-iso9660-image",
    "jar": "application/java-archive",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "js": "text/javascript",
    "json": "application/json",
    "jsonld": "application/ld+json",
    "m4a": "audio/mp4",
    "md": "text/markdown",
    "mid": "audio/midi",
    "midi": "audio/midi",
    "mjs": "text/javascript",
    "mkv": "video/x-matroska",
    "mov": "video/quicktime",
    "mp3": "audio/mpeg",
    "mp4": "video/mp4",
    "mpeg": "video/mpeg",
    "msi": "application/x-msi",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odt": "application/vnd.oasis.opendocument.text",
    "oga": "audio/ogg",
    "ogv": "video/ogg",
    "ogx": "application/ogg",
    "opus": "audio/opus",
    "otf": "font/otf",
    "pdf": "application/pdf",
    "php": "application/x-httpd-php",
    "png": "image/png",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ps": "application/postscript",
    "psd": "image/vnd.adobe.photoshop",
    "py": "text/x-python",
    "rar": "application/vnd.rar",
    "rpm": "application/x-redhat-package-manager",
    "rtf": "application/rtf",
    "sh": "application/x-sh",
    "sql": "application/sql",
    "svg": "image/svg+xml",
    "swf": "application/x-shockwave-flash",
    "tar": "application/x-tar",
    "tgz": "application/gzip",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "ts": "video/mp2t",
    "ttf": "font/ttf",
    "txt": "text/plain",
    "vsd": "application/vnd.visio",
    "wasm": "application/wasm",
    "wav": "audio/wav",
    "weba": "audio/webm",
    "webm": "video/webm",
    "webp": "image/webp",
    "woff": "font/woff",
    "woff2": "font/woff2",
    "xhtml": "application/xhtml+xml",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xml": "application/xml",
    "yaml": "text/yaml",
    "yml": "text/yaml",
    "zip": "application/zip",
    "jsonl": "text/jsonl",
}


def normalize_mime_type(mime_type: str) -> str:
    """Strip optional MIME parameters (e.g. '; charset=utf-8') and lowercase the media type."""
    return mime_type.split(";", 1)[0].strip().lower()


def is_text_mime_type(mime_type: str) -> bool:
    """Return True if `mime_type` represents a text-based media type."""
    base_mime = normalize_mime_type(mime_type)
    return base_mime == "text" or base_mime.startswith("text/")


def detect_mime_type(
    *,
    extension: str,
    content: str | bytes,
    default: str,
) -> str:
    """Determine the MIME media type of a file or buffer using extension and content sniffing.

    Detection precedence:
    1. Looks up the file extension in `common_mime_types`.
    2. If not matched, inspects the binary content header (magic bytes) via `filetype.guess_mime`.
    3. If neither matches, returns the provided `default` MIME type.

    Args:
        extension: File extension (with or without leading dot, e.g., ".html", "png").
        content: The text or binary content of the file used for signature sniffing.
        default: Fallback MIME type to return if detection fails (e.g., "text/plain").

    Returns:
        The detected MIME type string or the default.
    """
    # 1. Check known extension mapping (case-insensitive, strip leading dot)
    kind = common_mime_types.get(extension.lower().lstrip("."), None)

    # 2. Sniff content magic bytes using `filetype`
    if kind is None:
        if isinstance(content, str):
            content = content.encode("utf-8")
        kind = filetype.guess_mime(content)

    # 3. Fallback to provided default
    return kind or default
