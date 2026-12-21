"""Log lines carry codes, IDs, counts and timings only."""
import json
import logging

import pytest

from app.utils.logger import log_stage


def test_one_json_line_per_event(caplog):
    with caplog.at_level(logging.INFO, logger="component_a"):
        event = log_stage(trace_id="TRACE-1", ingestion_id="ING-1", stage="receive", status="ok", duration_ms=3)
    assert json.loads(caplog.records[-1].getMessage()) == event
    assert event == {"trace_id": "TRACE-1", "ingestion_id": "ING-1", "stage": "receive", "status": "ok",
                     "duration_ms": 3}


def test_unknown_fields_are_refused():
    with pytest.raises(ValueError):
        log_stage(stage="receive", filename="salary-review.pdf")


@pytest.mark.parametrize("value", ["Paid leave is 20 days", "x" * 65])
def test_text_cannot_pose_as_an_id(value):
    with pytest.raises(ValueError):
        log_stage(stage="receive", document_id=value)


def test_counts_must_be_numbers():
    with pytest.raises(ValueError):
        log_stage(stage="extract", page_count="12 pages")
