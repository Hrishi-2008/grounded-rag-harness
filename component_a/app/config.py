"""Settings for Component A. Every limit and policy comes from here, never from the uploader.

Values load from environment variables prefixed COMPONENT_A_ (or a local .env file).
"""
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="COMPONENT_A_", env_file=".env", extra="ignore")

    context_signing_key: SecretStr                # shared only with the trusted upstream service
    allowed_types: list[str] = ["pdf", "docx", "txt", "csv", "html"]
    max_file_size_mb: int = 25
    max_pages: int = 500
    max_render_pixels: int = 25_000_000           # about A3 at 300 dpi
    max_unzipped_size_mb: int = 100               # stops ZIP bombs inside DOCX files
    ocr_dpi: int = 300
    ocr_languages: str = "eng"
    ocr_timeout_per_page_seconds: int = 30
    ocr_min_confidence: int = 60                  # mean word confidence (0-100) under which a page gets LOW_OCR_CONFIDENCE
    scanner_timeout_seconds: float = 60
    mixed_page_min_extra_words: int = 3
    max_attempts: int = 3
    allow_partial_delivery: bool = False
    tracker_db_path: str = "component_a.sqlite3"   # SQLite file for versions and outcomes (git-ignored)
    txt_window_lines: int = 100          # a TXT file with no headings is split into windows of this many lines
    table_rows_per_block: int = 50       # long tables are split into table blocks of this many rows
    pdf_heading_ratio: float = 1.2       # a PDF line this much larger than body text is a heading
    spacy_model: str = "en_core_web_lg"
    yara_rules_dir: str = "rules"
    pii_categories: list[str] = ["PERSON", "EMAIL", "PHONE", "GOV_ID"]   # ADDRESS once a tested recognizer passes
    pii_min_score: float = 0.3           # Presidio findings scored lower are ignored (phones score 0.4)
    security_policy_version: str = "sec-v1"
    redaction_policy_version: str = "redact-v2"     # v2: "password is ..." secrets, names in tables
    pipeline_version: str = "component-a/1.2.0"
    # How allowed_groups are written in the signed access context (decision OD-01):
    #   bare       "all-employees": B adds the "group:" prefix once (B's current adapter)
    #   canonical  "group:all-employees": already prefixed, as B's search side expects
    principal_format: Literal["bare", "canonical"] = "bare"
    # Tenant IDs (decision OD-02): "lower" trims and lowercases them after the signature check,
    # so "ACME" and "acme" are one tenant everywhere; "exact" keeps them as signed.
    tenant_id_case: Literal["lower", "exact"] = "lower"
    dev_mode: bool = True                          # synthetic files only; real uploads stay off
