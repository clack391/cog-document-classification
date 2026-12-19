"""Read one document file into the text the model reads (decision 4, #2).

The input names a file by `path`. The format is detected from the file's first
bytes, never from its name, because filenames can be wrong. Today only plain
text and markdown are read; PDF, scanned images and DOCX are recognised and
refused until the extraction prototype (#3) reads them. Old Word `.doc` files
are refused for good: no permissively licensed Python library reads them.

Problems never repeat the path, because filenames can contain personal data
and problems are part of the result.
"""
import hashlib
import zipfile
from pathlib import Path

# Starting points from decision 4, tuned once live runs show the timings.
MAX_FILE_BYTES = 25 * 1024 * 1024   # larger files are refused
MAX_TEXT_CHARS = 8_000              # what fits beside the questions and thinking in Qwen's 8,192 tokens

ROOT = Path(__file__).resolve().parent.parent

TEXT = "text"
PDF, PNG, JPEG, DOCX, DOC = "pdf", "png", "jpeg", "docx", "doc"
_COMING = {PDF: "PDF", PNG: "PNG image", JPEG: "JPEG image", DOCX: "DOCX"}


class DocumentError(Exception):
    """The document can't be read. The message is safe to report: it never
    contains the path."""


def resolve(path):
    """An absolute path as given; a relative one is relative to the Cog's
    folder, so it means the same file whatever the working directory."""
    path = Path(path).expanduser()
    return path if path.is_absolute() else ROOT / path


def detect_format(head, path):
    """The format from the file's first bytes; None when it isn't one we know."""
    if head.startswith(b"%PDF-"):
        return PDF
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if head.startswith(b"\xff\xd8\xff"):
        return JPEG
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return DOC
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as archive:
                return DOCX if "word/document.xml" in archive.namelist() else None
        except zipfile.BadZipFile:
            return None
    return TEXT


def read(path):
    """The document's text and facts about the file, or DocumentError.

    Returns {"format", "size", "sha256", "text", "trimmed"}: `text` is at most
    MAX_TEXT_CHARS, and `trimmed` says whether it was cut."""
    path = resolve(path)
    try:
        if not path.is_file():
            raise DocumentError("the file at `path` does not exist or is not a file")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DocumentError(f"the file is {size:,} bytes, over the limit of {MAX_FILE_BYTES:,}")
        data = path.read_bytes()
    except OSError as exc:
        raise DocumentError(f"the file at `path` can't be read ({type(exc).__name__})") from None

    kind = detect_format(data[:8], path)
    if kind == DOC:
        raise DocumentError("old Word .doc files are not supported; save the document as DOCX or PDF")
    if kind in _COMING:
        raise DocumentError(f"{_COMING[kind]} files are not read yet; extraction comes with #3")
    if kind is None:
        raise DocumentError("the file is not a supported format (plain text, markdown, PDF, PNG, JPEG or DOCX)")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DocumentError("the file is not UTF-8 text, and not another supported format") from None
    if "\x00" in text:
        raise DocumentError("the file is binary, not text, and not another supported format")
    # The same document reads the same on every system, whatever its line endings.
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    trimmed = len(text) > MAX_TEXT_CHARS
    return {"format": kind, "size": size, "sha256": hashlib.sha256(data).hexdigest(),
            "text": text[:MAX_TEXT_CHARS] if trimmed else text, "trimmed": trimmed}
