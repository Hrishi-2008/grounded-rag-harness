"""Test console for Component B. Run from the repo root: streamlit run frontend/app.py"""
import json, os, uuid

import psycopg
import streamlit as st

OFFLINE = os.environ.get("B_UI_OFFLINE") == "1"
ADMIN = os.environ.get("B_UI_ADMIN") == "1"
if OFFLINE:
    import offline
    offline.install()

from component_b import facade, lifecycle
from component_b.a_schema import NormalizedDocument
from component_b.contracts import IngestionManifest, SearchContext
from component_b.errors import BException
from component_b.lifecycle.failures import list_failed
from component_b.store import ingest

DSN = os.environ.get("B_DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/component_b")

st.set_page_config(page_title="Component B console", layout="wide")
st.title("Component B console")
if OFFLINE:
    st.warning("Offline mode: stand-in embeddings. Vector ranking is meaningless.")

def attempt(fn):
    """Run a call and show B's error code instead of a traceback."""
    try:
        return fn()
    except BException as e:
        st.error(f"{e.error.error_code}: {e.error.message}")
    except Exception as e:
        st.error(f"{type(e).__name__}: {e}")

def split(text):
    return [x.strip() for x in text.split(",") if x.strip()]

with st.sidebar:
    st.header("Who is searching")
    tenant = st.text_input("Tenant", "acme")
    principals = st.text_input("Principals (comma separated)", "group:all-employees")
    deadline = st.number_input("Deadline (ms)", 1, 60000, 5000)

def context():
    return SearchContext(tenant_id=tenant, principals=split(principals),
                         request_id=f"UI-{uuid.uuid4().hex[:8]}", deadline_ms=int(deadline))

search_tab, add_tab, chunk_tab, admin_tab = st.tabs(["Search", "Add document", "Inspect chunk", "Admin and health"])

with search_tab:
    query = st.text_input("Query")
    c1, c2, c3 = st.columns(3)
    k = c1.number_input("k", 1, 200, 5)
    trust = c2.multiselect("Trust level", ["approved", "draft", "external", "archived"])
    doc_types = c3.text_input("Doc types (comma separated)")
    old = st.checkbox("Include superseded versions")
    floor = st.slider("Hide vector results scoring below", 0.0, 1.0, 0.0, 0.05)
    if st.button("Search", type="primary"):
        filters = {"include_superseded": old, "trust_level": trust or None,
                   "doc_type": split(doc_types) or None}
        columns = st.columns(2)
        for col, name, fn in zip(columns, ["Keyword (BM25)", "Vector"],
                                 [facade.keyword_search, facade.vector_search_text]):
            with col:
                st.subheader(name)
                res = attempt(lambda: fn(context(), query, k=int(k), filters=filters))
                if res is None:
                    continue
                st.caption(f"{res.returned} results in {res.took_ms} ms")
                shown = [r for r in res.results if name != "Vector" or r.score >= floor]
                if len(shown) < len(res.results):
                    st.caption(f"{len(res.results) - len(shown)} hidden by the score limit")
                for r in shown:
                    ch = r.chunk
                    with st.expander(f"{r.rank}. {ch.document_id} {ch.document_version} (score {r.score:.3f})", expanded=r.rank <= 3):
                        st.text(ch.text)
                        st.code(ch.chunk_id, language=None)
                with st.popover("Raw response"):
                    st.json(res.model_dump(mode="json"))

with add_tab:
    if not ADMIN:
        st.info("Admin only. Restart with B_UI_ADMIN=1 to add documents.")
    doc = st.file_uploader("Component A document (.json)", type="json")
    man = st.file_uploader("Manifest (.json)", type="json")
    if st.button("Ingest", disabled=not (ADMIN and doc and man)):
        result = attempt(lambda: ingest(
            NormalizedDocument.model_validate_json(doc.getvalue()),
            IngestionManifest.model_validate_json(man.getvalue()), DSN))
        if result:
            st.success(f"{result.document_id} {result.document_version}: {result.status}, {result.chunks} chunks")

with chunk_tab:
    chunk_id = st.text_input("Chunk ID (copy it from a search result)").strip()
    if st.button("Inspect", disabled=not chunk_id):
        views = {
            "Chunk": lambda: facade.get_chunks(context(), [chunk_id]),
            "Parent section": lambda: facade.get_parent(context(), chunk_id),
            "Neighbors": lambda: facade.get_neighbors(context(), chunk_id),
            "Source map": lambda: facade.get_origins(context(), [chunk_id]),
        }
        for name, fn in views.items():
            st.subheader(name)
            out = attempt(fn)
            if not out:
                st.info("Nothing returned (missing, or not readable by these principals).")
                continue
            items = out if isinstance(out, list) else [out]
            st.json([i.model_dump(mode="json") for i in items], expanded=1)

with admin_tab:
    st.caption("These use the admin connection and ignore the principals in the sidebar.")
    if st.button("Check health"):
        ready = attempt(facade.check_ready)
        health = attempt(facade.health)
        for out in (ready, health):
            if out:
                st.json(out.model_dump(mode="json"))
    if st.button("List failed documents", disabled=not ADMIN):
        def failed():
            with psycopg.connect(DSN) as conn:
                return list_failed(conn, tenant)
        rows = attempt(failed)
        if rows is not None:
            st.write([str(r) for r in rows] or "No failed documents.")
    doc_id = st.text_input("Document ID")
    acl = st.text_input("New access list (comma separated)", placeholder="group:hr")
    sure = st.checkbox("I want to change this document")
    a, b = st.columns(2)
    def admin(fn):
        with psycopg.connect(DSN) as conn:
            return fn(conn)
    if a.button("Update access", disabled=not (ADMIN and sure and doc_id)):
        n = attempt(lambda: admin(lambda c: lifecycle.update_acl(c, doc_id, split(acl), tenant_id=tenant)))
        if n is not None:
            st.success(f"Access updated ({n}).")
    if b.button("Delete document", disabled=not (ADMIN and sure and doc_id)):
        if attempt(lambda: admin(lambda c: lifecycle.delete(c, doc_id, tenant_id=tenant))):
            st.success("Deleted.")
