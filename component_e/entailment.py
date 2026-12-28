"""Local CPU inference, pinned cross-encoder/nli-MiniLM2-L6-H768."""

import math
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Literal

REVISION = "b95119ce93d3e065de6214e38cd4a97b0f2f2c6d"
SHA256_FILES = {
    "82139106e603ee4e1d5bc99d056ccbed5a92bc24848b1b5a7137c26e00d0dbf6": "tokenizer.json",
    "449024a8711a3e655cad410cb2192158f9897fc2a32b65dbb817922351150db7": "model.onnx",
}


class Entailment:
    def __init__(self, root: Path, threshold: float = 0.99):
        if not 0.5 < threshold <= 1:
            raise ValueError("Invalid threshold")
        self.threshold = threshold
        for digest, filename in SHA256_FILES.items():
            if sha256((root / filename).read_bytes()).hexdigest() != digest:
                raise ValueError("Model checksum mismatch")
        self.tokenizer = import_module("tokenizers").Tokenizer.from_file(
            str(root / "tokenizer.json")
        )
        self.tokenizer.no_truncation()
        ort = import_module("onnxruntime")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(root / "model.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    def scores(self, texts: tuple[str, ...], claim: str) -> tuple[float, ...]:
        pair = self.tokenizer.encode("\n".join(texts), claim)
        if len(pair.ids) > 512:
            return ()
        fields = {
            "input_ids": [pair.ids],
            "attention_mask": [pair.attention_mask],
            "token_type_ids": [pair.type_ids],
        }
        logits = self.session.run(
            None, {i.name: fields[i.name] for i in self.session.get_inputs()}
        )[0][0]
        weights = [math.exp(float(x - max(logits))) for x in logits]
        return tuple(x / sum(weights) for x in weights)

    def __call__(
        self, texts: tuple[str, ...], claim: str
    ) -> Literal["entailed", "contradiction", "neutral", "unknown"]:
        scores = self.scores(texts, claim)
        if not scores or not all(map(math.isfinite, scores)):
            return "unknown"
        if scores[1] >= self.threshold:
            return "entailed"
        if scores[0] >= 0.5:
            return "contradiction"
        return "neutral" if scores[2] >= 0.5 else "unknown"
