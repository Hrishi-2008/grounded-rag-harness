"""The format comes from the bytes; unreadable files get distinct codes."""
import pytest

from app.ingestion.validator import MIME_TYPES, validate
from app.schemas.errors import ErrorCode, IngestionError
from tests.fixtures import synthetic as f

ALL = ["pdf", "docx", "txt", "csv", "html"]


def check(data, filename="file", declared=None, allowed=ALL, max_pages=500):
    return validate(data, filename, declared, allowed, max_pages)


def code_of(data, filename="file", **kw):
    with pytest.raises(IngestionError) as e:
        check(data, filename, **kw)
    return e.value.code


@pytest.mark.parametrize("data,filename,expected", [
    (f.text_pdf(["one", "two"]), "x.pdf", "pdf"),
    (f.docx_bytes(), "x.docx", "docx"),
    (f.TXT, "x.txt", "txt"),
    (f.CSV, "x.csv", "csv"),
    (f.HTML, "x.html", "html"),
])
def test_supported_formats(data, filename, expected):
    result = check(data, filename)
    assert result.source_type == expected and result.mime_type == MIME_TYPES[expected]


def test_filename_does_not_decide_the_type():
    assert check(f.text_pdf(["one"]), "report.txt").source_type == "pdf"     # renamed PDF is still a PDF
    assert check(f.TXT, "report.pdf").source_type == "txt"


def test_csv_from_hint_or_declared_type():
    assert check(f.CSV, "export.csv").source_type == "csv"
    assert check(f.CSV, "export", declared="text/csv").source_type == "csv"
    assert check(f.CSV, "export").source_type == "txt"


def test_pdf_page_count():
    assert check(f.text_pdf(["a", "b", "c"]), "x.pdf").page_count == 3


def test_too_many_pages():
    assert code_of(f.text_pdf(["a", "b", "c"]), "x.pdf", max_pages=2) is ErrorCode.RESOURCE_LIMIT_EXCEEDED


def test_pdf_that_opens_without_a_password_is_accepted():
    assert check(f.encrypted_pdf(user_password=""), "x.pdf").page_count == 1


@pytest.mark.parametrize("data,expected", [
    (f.corrupt_pdf(), ErrorCode.CORRUPTED_FILE),
    (f.truncated_pdf(), ErrorCode.CORRUPTED_FILE),
    (f.corrupt_docx(), ErrorCode.CORRUPTED_FILE),
    (f.encrypted_pdf(), ErrorCode.ENCRYPTED_FILE),
    (f.encrypted_docx(), ErrorCode.ENCRYPTED_FILE),
    (f.legacy_doc(), ErrorCode.UNSUPPORTED_FORMAT),
    (f.zip_not_docx(), ErrorCode.UNSUPPORTED_FORMAT),
    (f.png_bytes(), ErrorCode.UNSUPPORTED_FORMAT),
    ("café".encode("latin-1"), ErrorCode.UNSUPPORTED_FORMAT),
    (b"abc\x00def", ErrorCode.UNSUPPORTED_FORMAT),
    (b"\xef\xbb\xbf  \n\n", ErrorCode.EMPTY_FILE),
])
def test_unreadable_files_get_distinct_codes(data, expected):
    assert code_of(data) is expected


def test_csv_structure():
    assert code_of(b"a,b\n1,2,3\n", "x.csv") is ErrorCode.CORRUPTED_FILE          # one cell too many
    assert code_of(b'a,b\n"unclosed,2\n', "x.csv") is ErrorCode.CORRUPTED_FILE      # broken quoting
    assert check(f.CSV, "x.csv").source_type == "csv"                              # quoted comma is fine


def test_type_switched_off_in_settings():
    assert code_of(f.HTML, "x.html", allowed=["pdf", "docx", "txt", "csv"]) is ErrorCode.UNSUPPORTED_FORMAT
