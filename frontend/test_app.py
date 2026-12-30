"""End-to-end check of the console's flows. Needs B_UI_OFFLINE=1 and a throwaway, migrated database."""
from pathlib import Path
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).with_name("app.py"))
FIX = Path("tests/component_b/fixtures/component_a")

def load():
    from component_b.a_schema import NormalizedDocument
    from component_b.contracts import IngestionManifest
    from component_b.store import ingest
    import offline; offline.install()
    record = NormalizedDocument.model_validate_json((FIX / "completed.json").read_text())
    manifest = IngestionManifest.model_validate_json((FIX / "completed.manifest.json").read_text())
    ingest(record, manifest)
    return record

def search(principals, tenant):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.text_input[0].set_value(tenant)
    at.sidebar.text_input[1].set_value(principals)
    next(t for t in at.text_input if t.label == "Query").set_value("holiday")
    next(b for b in at.button if b.label == "Search").click().run()
    assert not at.exception, at.exception
    return at

def test_allowed_group_sees_results_and_others_do_not():
    record = load()
    group = "group:" + record.access_context["allowed_groups"][0]
    allowed = search(group, record.tenant_id)
    assert not allowed.error and allowed.code, [e.value for e in allowed.error]
    assert not search("group:nobody", record.tenant_id).code
    assert not search(group, "other-tenant").code

def test_bad_principal_shows_error_code():
    at = search("hr", "acme")
    assert any("B_INVALID_REQUEST" in e.value for e in at.error)

def test_admin_actions_are_off_by_default(monkeypatch):
    monkeypatch.delenv("B_UI_ADMIN", raising=False)
    at = AppTest.from_file(APP, default_timeout=30).run()
    for label in ("Ingest", "Delete document", "Update access", "List failed documents"):
        assert next(b for b in at.button if b.label == label).disabled, label
