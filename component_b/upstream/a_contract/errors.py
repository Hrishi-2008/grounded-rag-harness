# fmt: off
# ruff: noqa
"""PINNED COPY of Component A's output contract. Do not edit by hand.

Source: component_a/app/schemas/errors.py  (A commit 8de33b3, "Component A v1.0")
Only the constants and code enums output.py uses.
Temporary, until A publishes its schema as an installable package (docs/component_b.md section 28).
tests/component_b/test_a_contract_drift.py fails when A's source differs from this copy.
"""
from enum import Enum

SCHEMA_VERSION = "1.0"
HASH_PATTERN = r"^sha256:[0-9a-f]{64}$"
VERSION_PATTERN = r"^v[1-9][0-9]*$"


class ErrorCode(str, Enum):
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    EMPTY_FILE = "EMPTY_FILE"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"
    CORRUPTED_FILE = "CORRUPTED_FILE"
    ENCRYPTED_FILE = "ENCRYPTED_FILE"
    MISSING_ACCESS_CONTEXT = "MISSING_ACCESS_CONTEXT"
    UNVERIFIED_ACCESS_CONTEXT = "UNVERIFIED_ACCESS_CONTEXT"
    POLICY_UNAVAILABLE = "POLICY_UNAVAILABLE"
    SCAN_FAILED = "SCAN_FAILED"
    SECURITY_BLOCKED = "SECURITY_BLOCKED"
    OCR_FAILED = "OCR_FAILED"
    PARTIAL_EXTRACTION = "PARTIAL_EXTRACTION"
    REDACTION_FAILED = "REDACTION_FAILED"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    DUPLICATE_DOCUMENT = "DUPLICATE_DOCUMENT"


class WarningCode(str, Enum):
    LOW_OCR_CONFIDENCE = "LOW_OCR_CONFIDENCE"
    IMAGE_TEXT_MAY_BE_MISSING = "IMAGE_TEXT_MAY_BE_MISSING"
    EXTERNAL_LINK = "EXTERNAL_LINK"
# Codes that may appear page by page inside a partial NormalizedDocument's errors[].
PAGE_ERROR_CODES = {ErrorCode.OCR_FAILED, ErrorCode.PARTIAL_EXTRACTION}
