"""Stage 03 risk checks on their own: PDF structure, DOCX package, YARA-X rules, failures and timeouts."""
import time

import pytest

from app.security import malware_scanner
from app.security.malware_scanner import docx_risks, load_rules, pdf_risks, scan, yara_matches
from app.schemas.errors import ErrorCode, IngestionError
from tests.fixtures import synthetic as f

MB = 1024 * 1024


def code_of(data, source_type, **overrides):
    with pytest.raises(IngestionError) as e:
        scan(data, source_type, f.settings(**overrides))
    return e.value.code


def test_pdf_risks():
    assert pdf_risks(f.handbook_pdf()) == set()
    assert {"/JS", "/JavaScript"} <= pdf_risks(f.pdf_with_javascript())
    assert pdf_risks(f.pdf_with_launch_action()) == {"/Launch"}
    assert pdf_risks(f.pdf_with_attachment()) == {"/EmbeddedFiles"}
    assert pdf_risks(f.pdf_opening_at_page_one()) == set()                    # page-view OpenAction is fine


def test_docx_risks():
    assert docx_risks(f.handbook_docx(), 100 * MB) == []
    assert docx_risks(f.docx_with_macro(), 100 * MB) == ["word/vbaProject.bin"]
    assert docx_risks(f.docx_with_embedded_object(), 100 * MB) == ["word/embeddings/oleObject1.bin"]
    assert docx_risks(f.docx_zip_bomb(), 1 * MB) == ["ZIP_BOMB"]


def test_starter_yara_rules():
    rules = load_rules(f.settings())
    assert yara_matches(rules, b"Paid leave is 20 days.", 5) == []
    assert yara_matches(rules, f.ANTIVIRUS_TEST_MARKER, 5) == ["eicar_test_file"]
    assert yara_matches(rules, f.EXE_INSIDE, 5) == ["embedded_windows_executable"]


@pytest.mark.parametrize("data,source_type", [
    (f.pdf_with_javascript(), "pdf"), (f.pdf_with_launch_action(), "pdf"), (f.pdf_with_attachment(), "pdf"),
    (f.docx_with_macro(), "docx"), (f.docx_with_embedded_object(), "docx"),
    (f.ANTIVIRUS_TEST_MARKER, "txt"), (f.EXE_INSIDE, "txt"),
])
def test_findings_are_blocked(data, source_type):
    assert code_of(data, source_type) is ErrorCode.SECURITY_BLOCKED


def test_zip_bomb_is_blocked():
    assert code_of(f.docx_zip_bomb(), "docx", max_unzipped_size_mb=1) is ErrorCode.SECURITY_BLOCKED


def test_clean_files_pass():
    for data, source_type in [(f.handbook_pdf(), "pdf"), (f.handbook_docx(), "docx"), (f.HANDBOOK_HTML, "html")]:
        scan(data, source_type, f.settings())


def test_rules_that_cannot_load_are_policy_unavailable(tmp_path):
    assert code_of(b"text", "txt", yara_rules_dir=str(tmp_path)) is ErrorCode.POLICY_UNAVAILABLE   # no rules
    (tmp_path / "broken.yar").write_text("rule broken { condition: }")
    assert code_of(b"text", "txt", yara_rules_dir=str(tmp_path)) is ErrorCode.POLICY_UNAVAILABLE   # bad rule


def test_a_slow_check_is_never_treated_as_clean(monkeypatch):
    monkeypatch.setattr(malware_scanner, "find_risks", lambda *a: time.sleep(2) or [])
    started = time.perf_counter()
    assert code_of(f.handbook_pdf(), "pdf", scanner_timeout_seconds=0.2) is ErrorCode.SCAN_FAILED
    assert time.perf_counter() - started < 1.5                                 # stopped waiting at the limit


def test_a_broken_check_is_never_treated_as_clean(monkeypatch):
    def broken(*args):
        raise RuntimeError("checker crashed")
    monkeypatch.setattr(malware_scanner, "find_risks", broken)
    assert code_of(f.handbook_pdf(), "pdf") is ErrorCode.SCAN_FAILED
