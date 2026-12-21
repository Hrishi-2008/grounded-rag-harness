"""Settings for Component A. Every limit and policy comes from here, never from the uploader.

Values load from environment variables prefixed COMPONENT_A_ (or a local .env file).
"""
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
    security_policy_version: str = "sec-v1"
    redaction_policy_version: str = "redact-v1"
    pipeline_version: str = "component-a/0.1.0"
    dev_mode: bool = True                          # synthetic files only; real uploads stay off
