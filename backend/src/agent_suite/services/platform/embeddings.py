"""Embedding models. The real one runs locally; the hashing one is for tests and needs no download."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from functools import lru_cache
from typing import Protocol

from agent_suite.config import get_settings

log = logging.getLogger(__name__)
_WORD = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    max_tokens: int  # what the model reads of one text; it ignores the rest

    def count_tokens(self, text: str) -> int: ...

    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...

    def encode_query(self, text: str) -> list[float]: ...


class SentenceTransformerEmbedder:
    """snowflake-arctic-embed-m-v1.5. Documents are encoded plainly; queries with the model's 'query' prompt,
    as its model card says. Vectors are normalised, so cosine similarity is a dot product.

    Searches encode their query in a worker thread, so the model is used by one thread at a time: its tokenizer is
    not safe to share between threads."""

    def __init__(self, model_name: str, cache_folder: str, device: str) -> None:
        from sentence_transformers import SentenceTransformer

        self.name = model_name
        self._lock = threading.Lock()
        self._model = SentenceTransformer(model_name, cache_folder=cache_folder, device=device)
        self.max_tokens = int(self._model.max_seq_length or 512)

    def count_tokens(self, text: str) -> int:
        with self._lock:
            return len(self._model.tokenizer.encode(text, add_special_tokens=True, truncation=False, verbose=False))

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            vectors = self._model.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False)
        return [list(map(float, v)) for v in vectors]

    def encode_query(self, text: str) -> list[float]:
        with self._lock:
            vector = self._model.encode([text], prompt_name="query", normalize_embeddings=True, show_progress_bar=False)
        return list(map(float, vector[0]))


class HashingEmbedder:
    """Deterministic bag-of-words vectors. Used by tests so they never load or download a model."""

    def __init__(self, dim: int = 768) -> None:
        self.name = "hashing-test-embedder"
        self.dim = dim
        self.max_tokens = 512

    def count_tokens(self, text: str) -> int:
        return len(_WORD.findall(text.lower()))

    def _encode(self, text: str) -> list[float]:
        vector = [0.0] * self.dim
        for word in _WORD.findall(text.lower()):
            bucket = int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16) % self.dim
            vector[bucket] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._encode(t) for t in texts]

    def encode_query(self, text: str) -> list[float]:
        return self._encode(text)


_override: Embedder | None = None
_load_error: str = ""


def set_embedder(embedder: Embedder | None) -> None:
    """Tests set the hashing embedder here."""
    global _override
    _override = embedder
    get_embedder.cache_clear()


@lru_cache(maxsize=1)
def get_embedder() -> Embedder | None:
    """The embedder in use, or None when the model cannot load. Search then uses keywords only."""
    global _load_error
    if _override is not None:
        return _override
    settings = get_settings()
    try:
        return SentenceTransformerEmbedder(
            settings.embedding_model, str(settings.models_dir), settings.embedding_device
        )
    except Exception as exc:  # any load failure means keyword-only search, said in the log and on the stats page
        _load_error = f"{type(exc).__name__}: {exc}"
        log.warning("Embedding model could not load; search falls back to keyword only. %s", _load_error)
        return None


def embedding_load_error() -> str:
    return _load_error
