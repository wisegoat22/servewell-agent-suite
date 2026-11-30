"""Download the embedding model into the local cache (data/models), so the demo never downloads."""

from __future__ import annotations

import sys

from sentence_transformers import SentenceTransformer

from agent_suite.config import get_settings


def main() -> int:
    settings = get_settings()
    model = SentenceTransformer(settings.embedding_model, cache_folder=str(settings.models_dir), device="cpu")
    vector = model.encode(["printer offline"], normalize_embeddings=True)
    print(f"Embedding model ready: {settings.embedding_model}, dimension {vector.shape[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
