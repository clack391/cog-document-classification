"""Read one document file into the text the model reads (decisions 3 and 4).

The input names a file by `path`. The format is detected from the file's first
bytes, never from its name, because filenames can be wrong:

- plain text and markdown are read as UTF-8;
- PDF: each page's text layer, and OCR for a page that has almost none, so a
  scanned PDF and a PDF with a few scanned pages both work;
- PNG and JPEG: OCR;
- DOCX: paragraphs and tables, in document order.

Old Word `.doc` files are refused: no permissively licensed Python library
reads them. Only the first MAX_TEXT_CHARS characters are kept, and reading
stops once there are enough, so a long document costs no more than a short one.
OCR reads at most MAX_OCR_PAGES pages within OCR_BUDGET_S seconds, inside the
240 seconds each stage of the Cog has.

Each process caches what it read, so check_input and state don't run OCR twice.
Nothing is written to disk: the text of a document stays in memory.

Problems never repeat the path, because filenames can contain personal data
and problems are part of the result.
"""
import contextlib
import hashlib
import io
import logging
import sys
import time
import zipfile
from pathlib import Path

# Starting points from decision 4, tuned once live runs show the timings.
MAX_FILE_BYTES = 25 * 1024 * 1024   # larger files are refused
MAX_TEXT_CHARS = 8_000              # what fits beside the questions and thinking in Qwen's 8,192 tokens
MAX_OCR_PAGES = 10                  # scanned pages read at most
OCR_BUDGET_S = 150                  # seconds of OCR at most, leaving room in the 240-second stage
OCR_DPI = 300                       # resolution scanned PDF pages are rendered at
MIN_PAGE_TEXT = 10                  # a PDF page with fewer characters of text than this is scanned

ROOT = Path(__file__).resolve().parent.parent

TEXT, PDF, PNG, JPEG, DOCX, DOC = "text", "pdf", "png", "jpeg", "docx", "doc"
FORMATS = (TEXT, PDF, PNG, JPEG, DOCX)

# Why only part of the text was read, for the text-trimmed warning.
TOO_LONG, OCR_PAGES, OCR_TIME = "too-long", "ocr-pages", "ocr-time"

_CACHE = {}


class DocumentError(Exception):
    """The document can't be read. The message is safe to report: it never
    contains the path."""


def resolve(path):
    """An absolute path as given; a relative one is relative to the Cog's
    folder, so it means the same file whatever the working directory."""
    path = Path(path).expanduser()
    return path if path.is_absolute() else ROOT / path


def detect_format(data):
    """The format from the file's content; None when it isn't one we know."""
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return DOC
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return DOCX if "word/document.xml" in archive.namelist() else None
        except zipfile.BadZipFile:
            return None
    return TEXT


def read(path):
    """The document's text and facts about the file, or DocumentError.

    Returns {"format", "size", "sha256", "page_count", "ocr_used", "text",
    "trimmed", "trim_reason"}. `text` is at most MAX_TEXT_CHARS; `trimmed` says
    whether any of the document's text was left unread, and `trim_reason` why.
    `page_count` is None for formats without pages (text and DOCX)."""
    path = resolve(path)
    try:
        if not path.is_file():
            raise DocumentError("the file at `path` does not exist or is not a file")
        stat = path.stat()
        if stat.st_size > MAX_FILE_BYTES:
            raise DocumentError(f"the file is {stat.st_size:,} bytes, over the limit of {MAX_FILE_BYTES:,}")
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key in _CACHE:
            return dict(_CACHE[key])
        data = path.read_bytes()
    except OSError as exc:
        raise DocumentError(f"the file at `path` can't be read ({type(exc).__name__})") from None

    kind = detect_format(data)
    if kind == DOC:
        raise DocumentError("old Word .doc files are not supported; save the document as DOCX or PDF")
    if kind is None:
        raise DocumentError("the file is not a supported format (plain text, markdown, PDF, PNG, JPEG or DOCX)")
    # Libraries must not print: a bridge's stdout is its JSON answer.
    with contextlib.redirect_stdout(sys.stderr):
        text, pages, ocr_used, reason = _READERS[kind](data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_TEXT_CHARS:
        text, reason = text[:MAX_TEXT_CHARS], reason or TOO_LONG
    document = {"format": kind, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "page_count": pages, "ocr_used": ocr_used, "text": text,
                "trimmed": reason is not None, "trim_reason": reason}
    _CACHE[key] = document
    return dict(document)


def _read_text(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DocumentError("the file is not UTF-8 text, and not another supported format") from None
    if "\x00" in text:
        raise DocumentError("the file is binary, not text, and not another supported format")
    return text, None, False, None


class _OCR:
    """OCR within the page and time limits, shared by all pages of a document."""

    def __init__(self):
        self.pages = 0
        self.deadline = time.monotonic() + OCR_BUDGET_S
        self.stopped = None     # OCR_PAGES or OCR_TIME once it can read no more

    def read(self, image):
        """The image's text, or None once the limits are reached."""
        import pytesseract
        if self.pages >= MAX_OCR_PAGES:
            self.stopped = OCR_PAGES
        remaining = self.deadline - time.monotonic()
        if remaining <= 1 and not self.stopped:
            self.stopped = OCR_TIME
        if self.stopped:
            return None
        try:
            text = pytesseract.image_to_string(image.convert("L"), timeout=remaining)
        except pytesseract.TesseractNotFoundError:
            raise DocumentError("OCR is not available: tesseract is not installed") from None
        except RuntimeError as exc:
            if "timeout" not in str(exc).lower():
                raise
            self.stopped = OCR_TIME
            return None
        self.pages += 1
        return text


def _read_pdf(data):
    import pypdf
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentError("the PDF is password-protected")
        count = len(reader.pages)
    except DocumentError:
        raise
    except Exception as exc:  # noqa: BLE001 - any parser failure means an unreadable PDF
        raise DocumentError(f"the PDF can't be read ({type(exc).__name__})") from None

    ocr, rendered, parts, reason = _OCR(), None, [], None
    for number in range(count):
        if sum(len(p) for p in parts) > MAX_TEXT_CHARS:
            reason = TOO_LONG
            break
        try:
            text = reader.pages[number].extract_text() or ""
        except Exception:  # noqa: BLE001 - a page whose text layer breaks is read like a scan
            text = ""
        if len("".join(text.split())) < MIN_PAGE_TEXT:
            if rendered is None:
                rendered = _open_pdfium(data)
            scanned = ocr.read(_render(rendered, number))
            if scanned is None:
                reason = ocr.stopped
                break
            text = scanned
        parts.append(text.strip())
    return "\n\n".join(p for p in parts if p), count, ocr.pages > 0, reason


def _open_pdfium(data):
    import pypdfium2
    try:
        return pypdfium2.PdfDocument(data)
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(f"the PDF's pages can't be rendered ({type(exc).__name__})") from None


def _render(document, number):
    return document[number].render(scale=OCR_DPI / 72).to_pil()


def _read_image(data):
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
    except (OSError, Image.DecompressionBombError, ValueError) as exc:
        raise DocumentError(f"the image can't be read ({type(exc).__name__})") from None
    text = _OCR().read(image)
    if text is None:
        raise DocumentError(f"OCR of the image did not finish within {OCR_BUDGET_S} seconds")
    return text, 1, True, None


def _read_docx(data):
    import docx
    from docx.table import Table
    try:
        document = docx.Document(io.BytesIO(data))
        parts = []
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                for row in block.rows:
                    seen, cells = set(), []
                    for cell in row.cells:      # a merged cell repeats: keep it once
                        if id(cell._tc) not in seen:
                            seen.add(id(cell._tc))
                            cells.append(cell.text.strip())
                    parts.append(" | ".join(c for c in cells if c))
            else:
                parts.append(block.text)
    except DocumentError:
        raise
    except Exception as exc:  # noqa: BLE001 - any parser failure means an unreadable DOCX
        raise DocumentError(f"the DOCX can't be read ({type(exc).__name__})") from None
    return "\n".join(p for p in parts if p.strip()), None, False, None


_READERS = {TEXT: _read_text, PDF: _read_pdf, PNG: _read_image, JPEG: _read_image, DOCX: _read_docx}
