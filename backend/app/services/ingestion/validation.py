"""Upload validation (design §9.5, FR-C1).

Extension and MIME are both checked against the allow-list before any bytes
are processed (design §8.1). Filenames are sanitised to prevent path traversal
(design §9.5).
"""

from __future__ import annotations

import os

from app.core.errors import FileTooLargeError, UnsupportedFileTypeError

#: Extension → canonical MIME type, restricted to the Phase 3 allow-list
#: (design FR-C1: "accepts PDF and DOCX. Other types are rejected").
_EXTENSION_TO_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


#: The ``documents.filename`` column is ``String(500)``; keep well inside it.
MAX_FILENAME_LENGTH = 255


def sanitise_filename(filename: str) -> str:
    """Strip any directory component, preventing path traversal (design §9.5).

    Both ``/`` and ``\\`` count as separators regardless of the server OS, so a
    Windows-style path from a browser is reduced the same way on Linux. A value
    like ``"../../etc/passwd"`` becomes ``"passwd"``. Control characters are
    dropped and the result is capped at :data:`MAX_FILENAME_LENGTH`, keeping the
    extension.
    """
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if ch.isprintable()).strip()
    if base in {"", ".", ".."}:
        return "upload"
    if len(base) > MAX_FILENAME_LENGTH:
        stem, extension = os.path.splitext(base)
        base = stem[: MAX_FILENAME_LENGTH - len(extension)] + extension
    return base


def validate_upload(
    *,
    filename: str,
    content_type: str | None,
    size_bytes: int,
    allowed_mime_types: list[str],
    max_size_bytes: int,
) -> str:
    """Validate an upload against the allow-list and size limit.

    Returns the canonical MIME type to store. Raises before any parsing is
    attempted (design §8.1: "Reject anything else with a clear error before
    any bytes are processed").

    Raises
    ------
    UnsupportedFileTypeError
        If the extension is not recognised or the MIME type is not allowed.
    FileTooLargeError
        If the upload exceeds ``max_size_bytes``.
    """
    _, extension = os.path.splitext(filename.lower())
    canonical_mime = _EXTENSION_TO_MIME.get(extension)

    if canonical_mime is None or canonical_mime not in allowed_mime_types:
        raise UnsupportedFileTypeError("Only PDF and DOCX files are supported.")

    # A browser-supplied Content-Type is advisory; only reject when it is
    # present and unambiguously wrong, rather than trusting it as the sole
    # gate (design §9.5: "extension AND MIME allow-list").
    if content_type and content_type not in (canonical_mime, "application/octet-stream"):
        raise UnsupportedFileTypeError("Only PDF and DOCX files are supported.")

    if size_bytes > max_size_bytes:
        max_mb = max_size_bytes // (1024 * 1024)
        raise FileTooLargeError(f"Files must be {max_mb} MB or smaller.")

    if size_bytes == 0:
        raise UnsupportedFileTypeError("The uploaded file is empty.")

    return canonical_mime


_PDF_MIME = "application/pdf"
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def check_signature(mime_type: str, content: bytes) -> None:
    """Reject a file whose bytes do not match its declared type.

    The extension and ``Content-Type`` are both client-controlled, so a renamed
    file would otherwise only fail later in the parser with a vague message. A
    PDF header may sit anywhere in the first 1 KiB (the spec allows leading
    junk); a DOCX is a ZIP package and must start with the ZIP signature.

    Raises
    ------
    UnsupportedFileTypeError
        If ``content`` does not look like ``mime_type``.
    """
    if mime_type == _PDF_MIME:
        matches = b"%PDF-" in content[:1024]
    elif mime_type == _DOCX_MIME:
        matches = content[:4] in (b"PK\x03\x04", b"PK\x05\x06")
    else:
        return
    if not matches:
        raise UnsupportedFileTypeError(
            "The file contents do not match its type. Upload a real PDF or DOCX file."
        )
