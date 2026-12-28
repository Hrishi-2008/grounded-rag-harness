"""Export JSON Schemas of Component B contracts to contracts/schemas/.

Usage: python scripts/export_schemas.py
"""

import json
from pathlib import Path

from component_b.contracts import EXPORTED_MODELS

OUT_DIR = Path(__file__).resolve().parent.parent / "contracts" / "schemas"


def render(model: type) -> str:
    return json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for model in EXPORTED_MODELS:
        (OUT_DIR / f"{model.__name__}.schema.json").write_text(render(model), encoding="utf-8")
        print(f"wrote {model.__name__}.schema.json")


if __name__ == "__main__":
    main()
