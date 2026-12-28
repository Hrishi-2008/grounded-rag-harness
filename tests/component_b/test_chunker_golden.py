"""Golden tests: chunker output on each A fixture vs checked-in expected JSON.

Regenerate after an intentional chunker change (and review the diff!):
    UPDATE_GOLDEN=1 uv run pytest tests/component_b/test_chunker_golden.py
"""

import json
import os
from pathlib import Path

import pytest

from component_b.chunker import chunk
from tests.component_b.helpers import ACCEPTED, enriched_fixture

GOLDEN = Path(__file__).parent / "golden"


@pytest.mark.parametrize("name", ACCEPTED)
def test_golden(name):
    parents, children = chunk(enriched_fixture(name))
    actual = {
        "parents": [p.model_dump(mode="json") for p in parents],
        "children": [c.model_dump(mode="json") for c in children],
    }
    path = GOLDEN / f"{name}.chunks.json"
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_text(json.dumps(actual, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert path.exists(), "run with UPDATE_GOLDEN=1 and review the file"
    assert actual == json.loads(path.read_text(encoding="utf-8"))
