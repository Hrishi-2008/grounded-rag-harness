"""One structured log line per stage: codes, IDs, counts and timings only.

Never document text, filenames or masked values. The allowed fields are fixed, and every value must be
a short ID, a code, a number or empty, so content cannot slip into a log line by accident.
"""
import json
import logging

logger = logging.getLogger("component_a")

ID_FIELDS = ("trace_id", "ingestion_id", "document_id", "document_version", "representation_id")
CODE_FIELDS = ("stage", "status", "error_code", "version_action")
COUNT_FIELDS = ("duration_ms", "page_count", "pages_processed", "ocr_pages", "attempt")


def log_stage(**fields) -> dict:
    """Emits one JSON line and returns the event, so tests can check exactly what was logged."""
    unknown = set(fields) - set(ID_FIELDS + CODE_FIELDS + COUNT_FIELDS)
    if unknown:
        raise ValueError(f"fields not allowed in logs: {sorted(unknown)}")
    event = {}
    for name in ID_FIELDS + CODE_FIELDS + COUNT_FIELDS:
        value = fields.get(name)
        if value is None:
            continue
        if name in COUNT_FIELDS:
            if not isinstance(value, int):
                raise ValueError(f"{name} must be a whole number")
        elif not isinstance(value, str) or len(value) > 64 or any(c.isspace() for c in value):
            raise ValueError(f"{name} must be a short ID or code")
        event[name] = value
    logger.info(json.dumps(event, sort_keys=True))
    return event
