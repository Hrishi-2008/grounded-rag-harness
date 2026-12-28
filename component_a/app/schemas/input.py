"""IngestionRequest: what the trusted upstream service sends with each file to ingest(file, request)."""
from pydantic import BaseModel, ConfigDict, Field


class IngestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1)          # a hint only; never trusted for type or identity
    source_id: str = Field(min_length=1)         # the trusted source system, for example hr-portal
    source_ref: str = Field(min_length=1)        # with tenant_id, decides document_id

    # Required for processing. They are optional here so that stage 01 can answer a missing value
    # with MISSING_ACCESS_CONTEXT or UNVERIFIED_ACCESS_CONTEXT instead of a raw validation error.
    tenant_id: str | None = None
    access_context: dict | None = None
    context_signature: str | None = None         # HMAC-SHA256 from the trusted upstream service

    declared_mime_type: str | None = None        # a hint, compared with the detected type
    title: str | None = None                     # shown in citations
    language: str | None = None                  # a hint for OCR, for example "en"
