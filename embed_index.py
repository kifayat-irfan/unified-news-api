"""Chunking + embeddings + FAISS vector index (the R in RAG).

  * Each article is split into ~500-word chunks with a 50-word overlap so
    no sentence is lost at a boundary.
  * Chunks are embedded with sentence-transformers all-MiniLM-L6-v2
    (384-dim, fast on CPU) and stored in a FAISS IndexFlatIP over
    L2-normalised vectors — i.e. inner product == cosine similarity.
  * For grouping, each article is represented by the embedding of its
    headline + full body (first ~4000 chars): same-event reports share
    names, places, quotes and numbers in the body even when their
    headlines take different angles, while different events share far
    less. (Headline + lead only was tried first on 2 Dec 2026 sample
    data; on the real 10-day dataset it scored same-event pairs as low
    as 0.66 while different-event pairs reached 0.64 — no usable gap.
    Full-text vectors separate them: same-event pairs >= 0.75,
    different-event pairs <= 0.746 across all 10 dates.)
"""
from __future__ import annotations

import os

import numpy as np

MODEL_NAME = "all-MiniLM-L6-v2"
CHUNK_WORDS = 500
CHUNK_OVERLAP = 50


def chunk_text(text: str, words: int = CHUNK_WORDS,
               overlap: int = CHUNK_OVERLAP) -> list[str]:
    toks = text.split()
    if len(toks) <= words:
        return [text]
    chunks, start = [], 0
    while start < len(toks):
        end = min(start + words, len(toks))
        chunks.append(" ".join(toks[start:end]))
        if end == len(toks):
            break
        start = end - overlap
    return chunks


class Embedder:
    def __init__(self, model_name: str = MODEL_NAME):
        from sentence_transformers import SentenceTransformer
        try:
            self.model = SentenceTransformer(model_name)
        except Exception as first_exc:
            # The model files are already in the local HF cache, but the
            # load still phones home (a HEAD request to huggingface.co).
            # If that network check fails (DNS / no network on the demo
            # machine — seen as "[Errno 11002] getaddrinfo failed"),
            # retry offline from the cache instead of failing the whole
            # request. Fresh machines still download first: the offline
            # retry only runs after the online attempt fails, and if the
            # retry fails too the original error is raised, unmasked.
            old = os.environ.get("HF_HUB_OFFLINE")
            os.environ["HF_HUB_OFFLINE"] = "1"
            try:
                self.model = SentenceTransformer(model_name)
            except Exception:
                raise first_exc
            finally:
                if old is None:
                    os.environ.pop("HF_HUB_OFFLINE", None)
                else:
                    os.environ["HF_HUB_OFFLINE"] = old

    def embed(self, texts: list[str]) -> np.ndarray:
        vecs = self.model.encode(texts, normalize_embeddings=True,
                                 show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)


def build_faiss(vectors: np.ndarray):
    import faiss
    index = faiss.IndexFlatIP(vectors.shape[1])
    index.add(vectors)
    return index


def article_vectors(articles: list[dict], embedder: Embedder) -> np.ndarray:
    """One vector per article: headline + full body (first 4000 chars).

    Full body, not headline+lead: two papers covering the same event
    often write different headlines/leads, but their bodies share the
    event's names, places, quotes and numbers — that is the signal that
    separates same-event pairs (>= 0.75) from different-event pairs
    (<= 0.746) on the real 10-day dataset.
    """
    texts = [(a["headline"] + ". " + a["text"][:4000]) for a in articles]
    return embedder.embed(texts)
