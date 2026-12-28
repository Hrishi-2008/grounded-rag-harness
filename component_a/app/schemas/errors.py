"""Error codes, warning codes and the outcome record (contract v1.0)."""
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class Retry(str, Enum):
    NO = "no"                 # a different file or request is needed
    LIMITED = "limited"       # A retries automatically, up to max_attempts
    AFTER_FIX = "after_fix"   # retried only once the cause is fixed


OutcomeStatus = Literal["failed", "rejected", "quarantined", "duplicate"]

# For a job that does not reach B: the outcome-record status and the retry rule of each code.
OUTCOME_RULES: dict[ErrorCode, tuple[str, Retry]] = {
    ErrorCode.UNSUPPORTED_FORMAT: ("rejected", Retry.NO),
    ErrorCode.FILE_TOO_LARGE: ("rejected", Retry.NO),
    ErrorCode.EMPTY_FILE: ("rejected", Retry.NO),
    ErrorCode.RESOURCE_LIMIT_EXCEEDED: ("rejected", Retry.NO),
    ErrorCode.CORRUPTED_FILE: ("failed", Retry.NO),
    ErrorCode.ENCRYPTED_FILE: ("rejected", Retry.AFTER_FIX),
    ErrorCode.MISSING_ACCESS_CONTEXT: ("rejected", Retry.AFTER_FIX),
    ErrorCode.UNVERIFIED_ACCESS_CONTEXT: ("rejected", Retry.AFTER_FIX),
    ErrorCode.POLICY_UNAVAILABLE: ("failed", Retry.LIMITED),
    ErrorCode.SCAN_FAILED: ("failed", Retry.LIMITED),
    ErrorCode.SECURITY_BLOCKED: ("quarantined", Retry.NO),
    ErrorCode.OCR_FAILED: ("failed", Retry.LIMITED),          # job level: no usable page at all
    ErrorCode.PARTIAL_EXTRACTION: ("failed", Retry.LIMITED),  # job level: no usable content at all
    ErrorCode.REDACTION_FAILED: ("failed", Retry.AFTER_FIX),
    ErrorCode.SCHEMA_INVALID: ("failed", Retry.AFTER_FIX),
    ErrorCode.DUPLICATE_DOCUMENT: ("duplicate", Retry.NO),
}

# Codes that may appear page by page inside a partial NormalizedDocument's errors[].
PAGE_ERROR_CODES = {ErrorCode.OCR_FAILED, ErrorCode.PARTIAL_EXTRACTION}

# The message stored with each code. Fixed text only: never a filename, document content or a value.
SAFE_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.UNSUPPORTED_FORMAT: "The file type is not supported",
    ErrorCode.FILE_TOO_LARGE: "The file is larger than the configured limit",
    ErrorCode.EMPTY_FILE: "The file is empty",
    ErrorCode.RESOURCE_LIMIT_EXCEEDED: "The file exceeds a configured page or size limit",
    ErrorCode.CORRUPTED_FILE: "The file is damaged and cannot be read",
    ErrorCode.ENCRYPTED_FILE: "The file is password-protected",
    ErrorCode.MISSING_ACCESS_CONTEXT: "The request has no tenant, access context or allowed groups",
    ErrorCode.UNVERIFIED_ACCESS_CONTEXT: "The access context signature does not match, or its tenant or groups are not in the agreed format",
    ErrorCode.POLICY_UNAVAILABLE: "A required policy could not be loaded",
    ErrorCode.SCAN_FAILED: "A risk check did not complete",
    ErrorCode.SECURITY_BLOCKED: "The file contains content that is not allowed",
    ErrorCode.OCR_FAILED: "No page could be read",
    ErrorCode.PARTIAL_EXTRACTION: "No usable content could be extracted",
    ErrorCode.REDACTION_FAILED: "Masking did not complete cleanly",
    ErrorCode.SCHEMA_INVALID: "The assembled record failed validation",
    ErrorCode.DUPLICATE_DOCUMENT: "Identical content was already processed under the current policy",
}


class IngestionError(Exception):
    """Raised inside a stage to stop the job. The pipeline turns it into an OutcomeRecord.

    It carries a code and page numbers only, never document content.
    """

    def __init__(self, code: ErrorCode, failed_pages: list[int] | None = None):
        super().__init__(code.value)
        self.code = code
        self.failed_pages = sorted(set(failed_pages or []))


class ExistingDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1)
    document_version: str = Field(pattern=VERSION_PATTERN)


class OutcomeRecord(BaseModel):
    """What A stores for a job that does not reach B. Never indexed."""
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    ingestion_id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)
    tenant_id: str | None = None             # null only when the request had none
    document_id: str | None = None           # null when the job stopped before identity was resolved
    document_version: str | None = Field(default=None, pattern=VERSION_PATTERN)
    content_hash: str | None = Field(default=None, pattern=HASH_PATTERN)  # null if rejected before hashing
    processing_status: OutcomeStatus
    error_code: ErrorCode
    message: str = Field(min_length=1)       # safe text: never document content or masked values
    failed_pages: list[int] = Field(default_factory=list)
    retryable: bool
    attempt: int = Field(ge=1)
    max_attempts: int = Field(ge=1)
    existing: ExistingDocument | None = None  # duplicates only

    @model_validator(mode="after")
    def follows_the_code_rules(self):
        status, retry = OUTCOME_RULES[self.error_code]
        if self.processing_status != status:
            raise ValueError(f"{self.error_code.value} must have processing_status {status}")
        if self.retryable != (retry is Retry.LIMITED):
            raise ValueError(f"{self.error_code.value} must have retryable={retry is Retry.LIMITED}")
        if (self.error_code is ErrorCode.DUPLICATE_DOCUMENT) != (self.existing is not None):
            raise ValueError("existing is required for duplicates and only for duplicates")
        if self.attempt > self.max_attempts:
            raise ValueError("attempt cannot exceed max_attempts")
        if self.failed_pages != sorted(set(self.failed_pages)) or any(p < 1 for p in self.failed_pages):
            raise ValueError("failed_pages must be sorted, unique page numbers")
        return self
