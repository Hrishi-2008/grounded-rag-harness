"""Write `chunk_ids` (default chunk size) into eval/golden.jsonl from the chunker output.

    python eval/label.py
A question with no answering chunk is an error: fix the question or its must_contain phrase.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from component_b.chunker import chunk  # noqa: E402
from component_b.metadata import enrich  # noqa: E402
from eval import harness  # noqa: E402


def label() -> int:
    questions = harness.load_golden()
    chunks = []
    for record, manifest in harness.load_corpus():
        # same rule as the index: an older version is superseded, so skip v1 of the handbook
        if record.document_id == "DOC001" and record.document_version == "v1":
            continue
        chunks += chunk(enrich(record, manifest))[1]
    lines, missing = [], []
    for q in questions:
        ids = [c.chunk_id for c in chunks if harness.answers(q, c.text)]
        if not ids:
            missing.append(q.id)
        lines.append(
            json.dumps(
                {
                    "id": q.id,
                    "question": q.question,
                    "must_contain": list(q.must_contain),
                    "chunk_ids": ids,
                },
                ensure_ascii=False,
            )
        )
    if missing:
        print("no answering chunk for:", ", ".join(missing))
        return 1
    harness.GOLDEN.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"labelled {len(lines)} questions")
    return 0


if __name__ == "__main__":
    raise SystemExit(label())
