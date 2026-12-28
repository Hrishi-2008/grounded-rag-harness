"""Stage 01, second half: decide the format from the bytes and check the file can be read.

The filename and declared MIME type are hints only. A renamed file can hold a different format, so the
type comes from the content. Unreadable files get distinct reasons: damaged (CORRUPTED_FILE), not
supported (UNSUPPORTED_FORMAT) or password-protected (ENCRYPTED_FILE). A PDF over max_pages, or with a
page that would render past max_render_pixels at ocr_dpi, fails with RESOURCE_LIMIT_EXCEEDED.

DOCX packages are only listed here, never unpacked: unpacking waits until the risk checks in stage 03
have looked for oversized (ZIP bomb) content.
"""
import csv
import io
import logging
import zipfile
from dataclasses import dataclass

from pypdf import PasswordType, PdfReader

from app.schemas.errors import ErrorCode, IngestionError

logging.getLogger("pypdf").setLevel(logging.ERROR)   # damaged PDFs are reported by code, not by warnings

MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "csv": "text/csv",
    "html": "text/html",
}
OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"        # old Office files and encrypted Office files
ENCRYPTED_PACKAGE = "EncryptedPackage".encode("utf-16-le")   # stream name inside an encrypted DOCX
DOCX_PARTS = {"[Content_Types].xml", "word/document.xml"}


@dataclass(frozen=True)
class Validated:
    source_type: str          # pdf, docx, txt, csv or html, from the content
    mime_type: str            # the detected MIME type, never the declared one
    page_count: int | None    # PDFs only; other formats are counted by their parser


def detect_format(data: bytes, filename_hint: str, declared_mime: str | None = None) -> str:
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if data.startswith(OLE_SIGNATURE):
        if ENCRYPTED_PACKAGE in data:
            raise IngestionError(ErrorCode.ENCRYPTED_FILE)       # a password-protected DOCX
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)       # an old .doc, .xls or .ppt file
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                names = set(package.namelist())
        except zipfile.BadZipFile:
            raise IngestionError(ErrorCode.CORRUPTED_FILE)
        if DOCX_PARTS <= names:
            return "docx"
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)       # a ZIP that is not a Word document
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)       # binary data, or not UTF-8
    if "\x00" in text:
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)       # binary data that happens to decode
    if text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
        return "html"
    if filename_hint.lower().endswith(".csv") or declared_mime == "text/csv":
        return "csv"                                              # TXT and CSV look alike as bytes
    return "txt"


def _check_pdf(data: bytes, max_pages: int, max_render_pixels: int | None, render_dpi: int) -> int:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and reader.decrypt("") == PasswordType.NOT_DECRYPTED:
            raise IngestionError(ErrorCode.ENCRYPTED_FILE)       # needs a password to open
        page_count = len(reader.pages)
        if page_count == 0:
            raise IngestionError(ErrorCode.CORRUPTED_FILE)
        if page_count > max_pages:
            raise IngestionError(ErrorCode.RESOURCE_LIMIT_EXCEEDED)
        if max_render_pixels:
            scale = render_dpi / 72                              # PDF sizes are in points (1/72 inch)
            for page in reader.pages:
                box = page.mediabox
                if float(box.width) * scale * float(box.height) * scale > max_render_pixels:
                    raise IngestionError(ErrorCode.RESOURCE_LIMIT_EXCEEDED)   # too big to render for OCR
    except IngestionError:
        raise
    except Exception:                                            # any parser failure means the file is damaged
        raise IngestionError(ErrorCode.CORRUPTED_FILE)
    return page_count


def _check_docx(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        if any(info.flag_bits & 0x1 for info in package.infolist()):
            raise IngestionError(ErrorCode.ENCRYPTED_FILE)       # password-protected entries


def _check_text(data: bytes, source_type: str) -> None:
    text = data.decode("utf-8-sig")
    if not text.strip():
        raise IngestionError(ErrorCode.EMPTY_FILE)               # only spaces, line breaks or a BOM
    if source_type == "csv":
        try:
            rows = [r for r in csv.reader(io.StringIO(text), strict=True) if any(c.strip() for c in r)]
        except csv.Error:
            raise IngestionError(ErrorCode.CORRUPTED_FILE)
        if not rows or any(len(row) != len(rows[0]) for row in rows):
            raise IngestionError(ErrorCode.CORRUPTED_FILE)       # every row needs one cell per header


def validate(data: bytes, filename_hint: str, declared_mime: str | None, allowed_types: list[str],
             max_pages: int, max_render_pixels: int | None = None, render_dpi: int = 300) -> Validated:
    source_type = detect_format(data, filename_hint, declared_mime)
    if source_type not in allowed_types:
        raise IngestionError(ErrorCode.UNSUPPORTED_FORMAT)
    page_count = None
    if source_type == "pdf":
        page_count = _check_pdf(data, max_pages, max_render_pixels, render_dpi)
    elif source_type == "docx":
        _check_docx(data)
    else:
        _check_text(data, source_type)
    return Validated(source_type, MIME_TYPES[source_type], page_count)
