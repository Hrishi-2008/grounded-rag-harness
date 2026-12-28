"""Export the proposed canonical wire schemas to a caller-selected directory."""
import argparse
import json
from pathlib import Path

from .integration_contract import AssessmentEnvelope, DecisionProjection, RetrievalSnapshot


def wire_schema(model):
    schema = model.model_json_schema()
    # The wire decoder requires all serialized fields, including defaults.
    for node in (schema, *schema.get("$defs", {}).values()):
        if node.get("type") == "object" and "properties" in node:
            node["required"] = list(node["properties"])
            node["additionalProperties"] = False
    return schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    for model in (AssessmentEnvelope, DecisionProjection, RetrievalSnapshot):
        (args.directory / f"{model.__name__}.json").write_text(
            json.dumps(wire_schema(model), ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8")


if __name__ == "__main__":
    main()
