"""Stand-ins for the model and tokenizer, for machines that cannot reach Hugging Face.
Vector ranking is meaningless with these. Use a throwaway database."""
import hashlib, re
import numpy as np
from component_b.chunker import tokens
from component_b.embedder import model
from component_b.embedder.config import DIMENSION

class _Words:
    def __call__(self, text, **_):
        spans = [m.span() for m in re.finditer(r"\w+|[^\w\s]", text)]
        return {"input_ids": spans, "offset_mapping": spans}

class _Hash:
    def encode(self, texts):
        seeds = (int.from_bytes(hashlib.sha256(t.encode()).digest()[:8], "big") for t in texts)
        return np.array([np.random.default_rng(s).normal(size=DIMENSION) for s in seeds], dtype=np.float32)

def install():
    words = _Words()
    tokens.get_tokenizer = lambda: words
    model._model = _Hash()
