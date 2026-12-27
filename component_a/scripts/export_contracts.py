"""Writes the JSON Schemas (contract v1.0 and the companion records) and the four samples into contracts/.

Run from the component_a folder:  python -m scripts.export_contracts
B builds against these files; the contract tests fail if they drift from the code.
"""
import json
from pathlib import Path

from app.schemas import IngestionRequest, NormalizedDocument, OutcomeRecord
from app.schemas.companion import Delivery, IntakeNotice, Receipt, Representation
from app.schemas.examples import SAMPLES

ROOT = Path(__file__).resolve().parent.parent / "contracts"
SCHEMAS = {
    "normalized_document.schema.json": NormalizedDocument,
    "outcome_record.schema.json": OutcomeRecord,
    "ingestion_request.schema.json": IngestionRequest,
    # companion records, v1 (app/schemas/companion.py); NormalizedDocument 1.0 is unchanged
    "representation.schema.json": Representation,
    "delivery.schema.json": Delivery,
    "intake_notice.schema.json": IntakeNotice,
    "receipt.schema.json": Receipt,
}


def schema_files() -> dict[str, str]:
    return {name: json.dumps(model.model_json_schema(), indent=2) + "\n" for name, model in SCHEMAS.items()}


def sample_files() -> dict[str, str]:
    return {f"{name}.json": json.dumps(build().model_dump(mode="json", exclude_none=False), indent=2) + "\n"
            for name, build in SAMPLES.items()}


def main() -> None:
    for folder, files in (("schema", schema_files()), ("samples", sample_files())):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (ROOT / folder / name).write_text(text, encoding="utf-8")
            print(f"wrote contracts/{folder}/{name}")


if __name__ == "__main__":
    main()
