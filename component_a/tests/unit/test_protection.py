"""Stage 06 rules on their own: normalization, secret rules, span merging and masking everywhere."""
import unicodedata

import pytest

from app.parsers.base import ParseResult, make_page
from app.processing.normalizer import normalize
from app.schemas.errors import ErrorCode, IngestionError
from app.schemas.output import Block, Location, Table
from app.security import pii_detector, redactor
from app.security.redactor import apply, merge, protect
from app.security.secret_scanner import secret_spans
from tests.fixtures import synthetic as f


def mask_secrets(text):
    spans = merge(secret_spans(text))
    return apply(text, spans), len(spans)


# --- Normalizer -------------------------------------------------------------------------------
def test_normalize_keeps_facts():
    facts = "H\u2082O at \u221210\u00b0C costs \u20b950,000 for 10\u201315 days, Section 4.2"
    assert normalize(facts) == facts
    assert unicodedata.normalize("NFKC", "H\u2082O") == "H2O"                  # why NFKC is not used
    assert normalize("cafe\u0301") == "caf\u00e9"                              # NFC joins the accent
    assert normalize("Paid leave is\n20 days.\x00\x0c") == "Paid leave is 20 days."
    assert normalize("4.2 Leave Policy\nPaid leave") == "4.2 Leave Policy\nPaid leave"
    assert normalize("a\n\n\n\nb") == "a\n\nb"
    assert normalize("co\u00adoperate\u200b with\ufeff HR") == "cooperate with HR"     # invisible marks go
    assert normalize("\u0915\u094d\u200d\u0937") == "\u0915\u094d\u200d\u0937"   # joiners stay


# --- Secret rules -----------------------------------------------------------------------------
def test_secret_rules():
    text = ("db: postgres://app:Pa55word!@db.internal/hr\npassword: hunter2xyz\napi_key=sk_test_51abc\n"
            f"AWS {f.FAKE_AWS_KEY}\ntoken {f.FAKE_GITHUB_TOKEN}\n"
            "-----BEGIN RSA PRIVATE KEY-----\nMIIBOgIBAAJBAK\n-----END RSA PRIVATE KEY-----")
    masked, found = mask_secrets(text)
    for value in ["Pa55word!", "hunter2xyz", "sk_test_51abc", f.FAKE_AWS_KEY, f.FAKE_GITHUB_TOKEN, "MIIBOgIBAAJBAK"]:
        assert value not in masked
    assert "postgres://app:[SECRET]@db.internal/hr" in masked and "password: [SECRET]" in masked
    assert found == 6 and mask_secrets(masked)[1] == 0                         # masking is stable


def test_overlapping_findings_merge_and_secret_wins():
    assert merge([(0, 5, "PERSON"), (3, 9, "SECRET"), (12, 15, "PHONE")]) == [(0, 9, "SECRET"), (12, 15, "PHONE")]
    assert apply("abcdefghijklmnop", [(0, 9, "SECRET"), (12, 15, "PHONE")]) == "[SECRET]jkl[PHONE]p"
    # an email the name model also took for a name (OCR read "rahul.mehta" as "rahul mehta")
    assert merge([(0, 23, "PERSON"), (6, 23, "EMAIL")]) == [(0, 23, "EMAIL")]


# --- Masking everywhere -----------------------------------------------------------------------
def parsed_with(blocks, tables=(), title=None):
    return ParseResult(pages=[make_page(blocks, Location(kind="lines", start=1, end=9))], tables=list(tables), title=title)


def test_heading_paths_match_masked_headings():
    heading = Block(block_id="s1-b1", type="heading", level=1, text="Notes for Priya Raman",
                    heading_path=["Notes for Priya Raman"])
    para = Block(block_id="s1-b2", type="paragraph", text="Paid leave is 20 days per year.",
                 heading_path=["Notes for Priya Raman"])
    safe = protect(parsed_with([heading, para]), "Priya Raman's notes", f.settings())
    blocks = safe.pages[0].blocks
    assert blocks[0].text == "Notes for [PERSON]" and blocks[1].heading_path == ["Notes for [PERSON]"]
    assert blocks[1].text == "Paid leave is 20 days per year."
    assert "Priya" not in safe.title
    assert safe.summary == {"PERSON": 2} and safe.redaction_status == "applied"   # heading and title


def test_table_cells_and_table_blocks_agree():
    table = Table(table_id="t1", page_number=None, location=Location(kind="lines", start=1, end=3),
                  heading_path=[], headers=["Name", "Phone", "Token"],
                  rows=[["Rahul Sharma", "+91 91234 56789", f.FAKE_GITHUB_TOKEN]])
    block = Block(block_id="s1-b1", type="table", table_id="t1", heading_path=[],
                  text=f"Name: Rahul Sharma | Phone: +91 91234 56789 | Token: {f.FAKE_GITHUB_TOKEN}")
    safe = protect(parsed_with([block], [table]), None, f.settings())
    assert safe.tables[0].headers == ["Name", "Phone", "Token"]                   # labels are kept
    assert safe.tables[0].rows == [["[PERSON]", "[PHONE]", "[SECRET]"]]
    assert safe.pages[0].blocks[0].text == "Name: [PERSON] | Phone: [PHONE] | Token: [SECRET]"
    assert safe.summary == {"PERSON": 1, "PHONE": 1, "SECRET": 1}


def test_nothing_to_mask_is_not_required():
    para = Block(block_id="s1-b1", type="paragraph", text="Paid leave is 20 days per year.", heading_path=[])
    safe = protect(parsed_with([para]), "Leave policy", f.settings())
    assert safe.summary == {} and safe.redaction_status == "not_required"


def test_anything_left_after_masking_stops_the_job(monkeypatch):
    monkeypatch.setattr(redactor.Masker, "leftovers", lambda self, text: True)
    para = Block(block_id="s1-b1", type="paragraph", text="Paid leave is 20 days per year.", heading_path=[])
    with pytest.raises(IngestionError) as e:
        protect(parsed_with([para]), None, f.settings())
    assert e.value.code is ErrorCode.REDACTION_FAILED


def test_missing_language_model_is_policy_unavailable():
    para = Block(block_id="s1-b1", type="paragraph", text="Paid leave.", heading_path=[])
    with pytest.raises(IngestionError) as e:
        protect(parsed_with([para]), None, f.settings(spacy_model="en_core_web_missing"))
    assert e.value.code is ErrorCode.POLICY_UNAVAILABLE


def test_dates_and_reference_numbers_are_facts_not_ids():
    text = "Effective from 2026-12-23; see form HR-104 and ticket 4500123456."
    para = Block(block_id="s1-b1", type="paragraph", text=text, heading_path=[])
    safe = protect(parsed_with([para]), None, f.settings())
    assert safe.pages[0].blocks[0].text == text and safe.redaction_status == "not_required"


def test_long_text_is_read_in_windows(monkeypatch):
    monkeypatch.setattr(pii_detector, "MAX_ANALYSIS_CHARS", 60)
    monkeypatch.setattr(pii_detector, "WINDOW_OVERLAP", 30)
    text = "Paid leave is 20 days per year. " * 4 + "Write to rahul@example.com today. " + "Leave ends. " * 6
    para = Block(block_id="s1-b1", type="paragraph", text=text, heading_path=[])
    masked = protect(parsed_with([para]), None, f.settings()).pages[0].blocks[0].text
    assert "rahul@example.com" not in masked and "Write to [EMAIL] today." in masked
