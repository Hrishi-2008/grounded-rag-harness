"""OCR for scanned PDF pages, and the mixed-page check (app/parsers/ocr.py)."""
import pytest
import pytesseract

from app.parsers import PARSERS, ocr, pdf_parser
from app.parsers.ocr import apply_ocr
from app.schemas.errors import ErrorCode, IngestionError, WarningCode
from tests.fixtures import synthetic as f


def read(data: bytes, **overrides):
    settings = f.settings(**overrides)
    parsed = PARSERS["pdf"](data, settings)
    count = apply_ocr(data, parsed, settings)
    return parsed, count


def codes(items):
    return [(i.code, i.page_number) for i in items]


# --- Scanned pages ----------------------------------------------------------------------------
def test_a_scanned_page_is_read():
    parsed, count = read(f.scanned_pdf())
    page = parsed.pages[0]
    assert (page.status, page.extraction_method, count) == ("ok", "ocr", 1)
    assert [b.block_id for b in page.blocks] == ["p1-b1"] and page.blocks[0].text == f.SCANNED_SENTENCE
    assert parsed.errors == [] and parsed.warnings == []
    assert parsed.extractors["ocr"].startswith("tesseract-") and parsed.extractors["render"].startswith("pypdfium2-")


def test_a_scanned_page_keeps_the_heading_path_in_force():
    data = f.join_pdfs(f.handbook_pdf(), f.scanned_pdf())
    before = PARSERS["pdf"](data, f.settings()).pages[1].blocks[-1].heading_path
    parsed, _ = read(data)
    assert before and parsed.pages[2].blocks[0].heading_path == before


def test_low_confidence_is_a_warning_not_a_failure():
    parsed, _ = read(f.scanned_pdf(), ocr_min_confidence=100)
    assert parsed.pages[0].status == "ok"
    assert codes(parsed.warnings) == [(WarningCode.LOW_OCR_CONFIDENCE, 1)]


def test_a_blank_scan_is_blank():
    parsed, _ = read(f.image_only_pdf())
    assert (parsed.pages[0].status, parsed.errors) == ("blank", [])


def test_a_scan_with_ink_but_no_words_fails():
    parsed, _ = read(f.failed_page_pdf())
    assert [p.status for p in parsed.pages] == ["ok", "failed", "ok"]
    assert codes(parsed.errors) == [(ErrorCode.OCR_FAILED, 2)]


def test_a_text_layer_that_cannot_be_decoded_is_read_with_ocr(monkeypatch):
    monkeypatch.setattr(pdf_parser, "_unreadable", lambda text: True)     # as if the font had no letter map
    parsed, _ = read(f.text_pdf([f.SCANNED_SENTENCE]))
    assert (parsed.pages[0].extraction_method, parsed.pages[0].text) == ("ocr", f.SCANNED_SENTENCE)


# --- Timeouts and setup problems ---------------------------------------------------------------
def test_a_page_that_times_out_is_tried_again(monkeypatch):
    real, calls = ocr._tesseract, []

    def slow_twice(image, settings):
        calls.append(1)
        if len(calls) < 3:
            raise ocr.OcrTimeout
        return real(image, settings)

    monkeypatch.setattr(ocr, "_tesseract", slow_twice)
    parsed, _ = read(f.scanned_pdf())
    assert len(calls) == 3 and parsed.pages[0].status == "ok"


def test_a_page_that_always_times_out_fails_after_max_attempts(monkeypatch):
    calls = []

    def always_slow(image, settings):
        calls.append(1)
        raise ocr.OcrTimeout

    monkeypatch.setattr(ocr, "_tesseract", always_slow)
    parsed, _ = read(f.scanned_pdf(), max_attempts=2)
    assert len(calls) == 2 and codes(parsed.errors) == [(ErrorCode.OCR_FAILED, 1)]


def test_missing_tesseract_stops_the_job(monkeypatch):
    def missing(*args, **kwargs):
        raise pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(pytesseract, "image_to_data", missing)
    with pytest.raises(IngestionError) as err:
        read(f.scanned_pdf())
    assert err.value.code is ErrorCode.POLICY_UNAVAILABLE


def test_a_missing_language_pack_stops_the_job():
    with pytest.raises(IngestionError) as err:
        read(f.scanned_pdf(), ocr_languages="zzz")
    assert err.value.code is ErrorCode.POLICY_UNAVAILABLE


# --- Mixed pages --------------------------------------------------------------------------------
def test_a_mixed_page_keeps_its_native_text_once_and_is_flagged():
    parsed, _ = read(f.mixed_pdf())
    page = parsed.pages[0]
    assert (page.status, page.extraction_method) == ("ok", "mixed")
    assert page.text.count(f.SCANNED_SENTENCE) == 1 and f.IMAGE_SENTENCE not in page.text
    assert codes(parsed.warnings) == [(WarningCode.IMAGE_TEXT_MAY_BE_MISSING, 1)]


def test_an_image_with_no_new_words_is_not_flagged():
    parsed, _ = read(f.mixed_pdf(in_image=f.SCANNED_SENTENCE))
    assert parsed.pages[0].extraction_method == "native" and parsed.warnings == []


def test_a_mixed_page_that_cannot_be_checked_is_flagged(monkeypatch):
    def always_slow(image, settings):
        raise ocr.OcrTimeout

    monkeypatch.setattr(ocr, "_tesseract", always_slow)
    parsed, _ = read(f.mixed_pdf(in_image=f.SCANNED_SENTENCE))
    assert parsed.pages[0].extraction_method == "native"                 # unchecked, so not called mixed
    assert codes(parsed.warnings) == [(WarningCode.IMAGE_TEXT_MAY_BE_MISSING, 1)]
