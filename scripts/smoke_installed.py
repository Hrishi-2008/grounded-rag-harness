"""Run by packaging_smoke.py inside the clean virtualenv: A record -> adapter -> chunks.

Usage: python -I smoke_installed.py <record.json> <manifest.json> <repository root>
"""

import json
import sys
from importlib import resources
from pathlib import Path


def main(record_path: str, manifest_path: str, repo: str) -> None:
    path_before = list(sys.path)

    import component_b
    from component_b import facade  # noqa: F401  (the read side imports too)
    from component_b.adapters import load_delivery
    from component_b.chunker import chunk
    from component_b.contracts import IngestionManifest
    from component_b.metadata import enrich
    from component_b.store.migrate import migration_files

    installed = Path(component_b.__file__).resolve()
    assert Path(repo).resolve() not in installed.parents, f"imported from the repo: {installed}"

    loaded = load_delivery(Path(record_path).read_bytes())
    record = loaded.document
    manifest = IngestionManifest.model_validate_json(Path(manifest_path).read_bytes())
    parents, children = chunk(
        enrich(record, manifest, representation_id=loaded.representation_id)
    )
    assert parents and children

    assert sys.path == path_before, "component_b changed sys.path"
    foreign = sorted(m for m in sys.modules if m.split(".")[0] in ("app", "component_a"))
    assert not foreign, f"component_b imported {foreign}"
    import app

    assert app.OWNER == "unrelated"  # the other package is still the one called app

    schema = resources.files("component_b.upstream.a_contract")
    json.loads((schema / "normalized_document.schema.json").read_text(encoding="utf-8"))
    assert migration_files(), "the wheel has no migrations"
    print(f"ok: {len(parents)} parents, {len(children)} chunks from {record.document_id}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
