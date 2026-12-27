"""Chunker constants. Changing any value that alters output must bump CHUNKER_VERSION."""

CHUNKER_VERSION = "chunker-1.1.0"

TOKENIZER_NAME = "BAAI/bge-small-en-v1.5"

PARENT_MAX_TOKENS = 1200
CHILD_TARGET_TOKENS = 256
CHILD_MAX_TOKENS = 400
OVERLAP_MAX_TOKENS = 50  # the repeated last sentence is only used if it is this short
WINDOW_OVERLAP_TOKENS = 40  # overlap between token windows of one over-long sentence
MIN_SECTION_TOKENS = 40  # smaller sections are merged into the next one
TABLE_ROWS_PER_CHUNK = 10
