"""Token counting with the embedding model's own tokenizer (loaded once)."""

import os
from functools import lru_cache

from .config import TOKENIZER_NAME


@lru_cache(maxsize=1)
def get_tokenizer():
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from transformers import AutoTokenizer

    # model_max_length is raised so counting long texts does not emit truncation warnings.
    return AutoTokenizer.from_pretrained(TOKENIZER_NAME, model_max_length=10**9)


@lru_cache(maxsize=200_000)
def count_tokens(text: str) -> int:
    return len(get_tokenizer()(text, add_special_tokens=False)["input_ids"])


def token_offsets(text: str) -> list[tuple[int, int]]:
    """Character span of every token in `text`."""
    enc = get_tokenizer()(text, add_special_tokens=False, return_offsets_mapping=True)
    return [(int(a), int(b)) for a, b in enc["offset_mapping"]]
