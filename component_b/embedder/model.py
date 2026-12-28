"""The embedding model: one lazy, process-wide instance (the only ML in Component B)."""

import os
import threading
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from .config import MODEL_NAME, MODEL_REVISION


class EmbeddingModel(Protocol):
    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """Return one row per text (shape [n, dimension])."""
        ...


class SentenceTransformerModel:
    def __init__(self, name: str = MODEL_NAME, revision: str = MODEL_REVISION) -> None:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(name, revision=revision)
        self._model.eval()  # inference only: no dropout

    @property
    def training(self) -> bool:
        return self._model.training

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        # Normalisation is done by our own code (embedder.l2_normalize) so it holds for any model.
        return np.asarray(
            self._model.encode(
                list(texts),
                batch_size=len(texts),
                convert_to_numpy=True,
                normalize_embeddings=False,
                show_progress_bar=False,
            ),
            dtype=np.float32,
        )


_named: dict[tuple[str, str], EmbeddingModel] = {}


def named_model(name: str, revision: str) -> EmbeddingModel:
    """Another model, loaded once (the next embedding during a model upgrade)."""
    key = (name, revision)
    if key not in _named:
        with _lock:
            if key not in _named:
                _named[key] = SentenceTransformerModel(name, revision)
    return _named[key]


_model: EmbeddingModel | None = None
_lock = threading.Lock()


def get_model() -> EmbeddingModel:
    """Load the real model once and reuse it."""
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                _model = SentenceTransformerModel()
    return _model
