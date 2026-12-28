"""Contract tests: the files B builds against are valid and match the code exactly."""
import json
from pathlib import Path

import pytest

from app.schemas import NormalizedDocument, OutcomeRecord, releasable
from scripts.export_contracts import schema_files, sample_files

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


@pytest.mark.parametrize("name", ["completed", "redacted", "partial"])
def test_document_samples_validate(name):
    data = json.loads((CONTRACTS / "samples" / f"{name}.json").read_text(encoding="utf-8"))
    doc = NormalizedDocument.model_validate(data)
    assert doc.schema_version == "1.0"


def test_failed_sample_is_an_outcome_record():
    data = json.loads((CONTRACTS / "samples" / "failed.json").read_text(encoding="utf-8"))
    record = OutcomeRecord.model_validate(data)
    assert record.error_code.value == "SCAN_FAILED" and record.retryable


def test_release_rules_on_samples():
    load = lambda n: NormalizedDocument.model_validate_json((CONTRACTS / "samples" / f"{n}.json").read_text())
    assert releasable(load("completed"), allow_partial_delivery=False)
    assert releasable(load("redacted"), allow_partial_delivery=False)
    assert not releasable(load("partial"), allow_partial_delivery=False)     # held while delivery is off
    assert releasable(load("partial"), allow_partial_delivery=True)


@pytest.mark.parametrize("folder,files", [("schema", schema_files), ("samples", sample_files)])
def test_contract_files_are_up_to_date(folder, files):
    for name, text in files().items():
        on_disk = (CONTRACTS / folder / name).read_text(encoding="utf-8")
        assert on_disk == text, f"contracts/{folder}/{name} is stale: run python -m scripts.export_contracts"


def test_required_field_missing_fails():
    data = json.loads((CONTRACTS / "samples" / "redacted.json").read_text(encoding="utf-8"))
    del data["content_hash"]
    with pytest.raises(ValueError):
        NormalizedDocument.model_validate(data)
