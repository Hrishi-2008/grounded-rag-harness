"""Embedding configuration. Model, revision and prefix scheme define EMBEDDING_VERSION: change any
of them and every vector and cache key changes with it (docs/component_b.md, M3)."""

from dataclasses import dataclass

MODEL_NAME = "BAAI/bge-small-en-v1.5"
# Pinned commit of the model repo on the Hugging Face Hub (checked 2026-12, `main` at that time).
MODEL_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
DIMENSION = 384

# From the model card: "In all cases, no instruction needs to be added to passages", and for
# retrieval queries "Represent this sentence for searching relevant passages: ".
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
PASSAGE_PREFIX = ""
PREFIX_SCHEME = "query-instr-v1"  # queries get QUERY_PREFIX, passages get none

EMBEDDING_VERSION = f"{MODEL_NAME}@{MODEL_REVISION}|norm=l2|prefix={PREFIX_SCHEME}"


@dataclass(frozen=True)
class EmbedderConfig:
    batch_size: int = 32
    max_attempts: int = 3  # per batch; docs/component_b.md: retry(..., tries=3)
    backoff_seconds: float = 0.5  # doubles after each failed attempt

    def __post_init__(self) -> None:
        if self.batch_size < 1 or self.max_attempts < 1:
            raise ValueError("batch_size and max_attempts must be >= 1")


DEFAULT_CONFIG = EmbedderConfig()
