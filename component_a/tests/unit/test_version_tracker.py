"""Stable document IDs and the new / revision / reprocess / duplicate decision."""
import pytest

from app.ingestion.version_tracker import Previous, VersionTracker, decide_version
from app.utils.hashing import content_hash

POLICY = "sec-v1|redact-v1|component-a/0.1.0"


def test_hash_format_and_determinism():
    h = content_hash(b"Paid leave is 20 days.")
    assert h == content_hash(b"Paid leave is 20 days.")
    assert h.startswith("sha256:") and len(h) == 7 + 64
    assert h != content_hash(b"Paid leave is 20 days!")          # one character changes the fingerprint


def test_decisions():
    assert decide_version(None, "h1", POLICY) == ("new", 1)
    assert decide_version(Previous(1, "h1", POLICY, "completed"), "h1", POLICY) == ("duplicate", 1)
    assert decide_version(Previous(1, "h1", POLICY, "completed"), "h2", POLICY) == ("revision", 2)
    assert decide_version(Previous(1, "h1", POLICY, "failed"), "h1", POLICY) == ("reprocess", 1)
    assert decide_version(Previous(1, "h1", "sec-v1|redact-v2|component-a/0.1.0", "completed"), "h1",
                          POLICY) == ("reprocess", 1)          # the masking rules changed


def test_document_ids_are_stable_and_per_tenant(tracker):
    a = tracker.document_id_for("TENANT_ACME", "hr-portal://documents/1")
    b = tracker.document_id_for("TENANT_ACME", "hr-portal://documents/2")
    c = tracker.document_id_for("TENANT_GLOBEX", "hr-portal://documents/1")
    assert (a, b, c) == ("DOC001", "DOC002", "DOC003")
    assert tracker.document_id_for("TENANT_ACME", "hr-portal://documents/1") == "DOC001"


def test_ids_survive_a_restart(tmp_path):
    path = str(tmp_path / "tracker.sqlite3")
    first = VersionTracker(path)
    doc = first.document_id_for("TENANT_ACME", "hr-portal://documents/1")
    first.close()
    second = VersionTracker(path)
    assert second.document_id_for("TENANT_ACME", "hr-portal://documents/1") == doc
    second.close()


def test_finish_rejects_unknown_status(tracker):
    tracker.record_start("ING-1", "TRACE-1", "TENANT_ACME", "hr-portal", "ref", "sec-v1", "redact-v1", "p")
    with pytest.raises(ValueError):
        tracker.finish("ING-1", "done")
