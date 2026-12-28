"""The pinned copy of A's contract (component_b/upstream/a_contract) still says what A's says.

A's source is compared as syntax trees and never imported. Skipped where component_a is absent."""

import ast
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PINNED = ROOT / "component_b" / "upstream" / "a_contract"
A_SCHEMAS = ROOT / "component_a" / "app" / "schemas"
A_JSON = ROOT / "component_a" / "contracts" / "schema" / "normalized_document.schema.json"
NOT_COPIED = {"releasable"}  # A's delivery check, not part of the schema
CHANGED = (
    "Component A changed its output contract: {what}. component_b/upstream/a_contract is a "
    "pinned copy (A commit 8de33b3). Agree the change with A's owner, refresh the copy and its "
    "header, then run B's suite."
)


def definitions(path: Path) -> dict[str, str]:
    """name -> syntax tree of each top-level class, function and constant (comments ignored)."""
    out = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ClassDef | ast.FunctionDef):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign):
            out[node.targets[0].id] = ast.dump(node)
        elif isinstance(node, ast.AnnAssign):
            out[node.target.id] = ast.dump(node)
    return out


def differences(pinned: dict, theirs: dict, names) -> list[str]:
    return sorted(n for n in names if pinned.get(n) != theirs.get(n))


def present(path: Path) -> Path:
    if not path.exists():
        pytest.skip(f"{path.relative_to(ROOT)} is not in this checkout")
    return path


def test_the_models_and_validators_are_as_a_has_them():
    theirs = definitions(present(A_SCHEMAS / "output.py"))
    pinned = definitions(PINNED / "output.py")
    changed = differences(pinned, theirs, (set(theirs) | set(pinned)) - NOT_COPIED)
    assert not changed, CHANGED.format(what=f"output.py differs in {', '.join(changed)}")


def test_the_constants_and_codes_are_as_a_has_them():
    theirs = definitions(present(A_SCHEMAS / "errors.py"))
    pinned = definitions(PINNED / "errors.py")
    changed = differences(pinned, theirs, pinned)
    assert not changed, CHANGED.format(what=f"errors.py differs in {', '.join(changed)}")


def test_the_exported_json_schema_is_as_a_has_it():
    theirs = json.loads(present(A_JSON).read_text(encoding="utf-8"))
    pinned = json.loads((PINNED / A_JSON.name).read_text(encoding="utf-8"))
    assert pinned == theirs, CHANGED.format(what=f"{A_JSON.name} differs")


def test_the_pinned_models_produce_the_pinned_schema():
    from component_b.a_schema import NormalizedDocument

    pinned = json.loads((PINNED / A_JSON.name).read_text(encoding="utf-8"))
    assert NormalizedDocument.model_json_schema() == pinned


def test_a_change_in_a_would_be_noticed(tmp_path):
    source = (present(A_SCHEMAS / "output.py")).read_text(encoding="utf-8")
    edited = tmp_path / "output.py"
    edited.write_text(source.replace("page_count: int = Field(ge=1)", "page_count: int"), "utf-8")
    pinned = definitions(PINNED / "output.py")
    assert differences(pinned, definitions(edited), pinned) == ["NormalizedDocument"]


def test_b_never_touches_sys_path_or_imports_a():
    for path in (ROOT / "component_b").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.Attribute) and node.attr == "path":
                assert getattr(node.value, "id", "") != "sys", f"{path} uses sys.path"
                continue
            else:
                continue
            assert not {n.split(".")[0] for n in names} & {"app", "component_a"}, path
