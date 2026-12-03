"""Chunking + embeddings + FAISS vector index (the R in RAG).

  * Each article is split into ~500-word chunks with a 50-word overlap so
    no sentence is lost at a boundary.
  * Chunks are embedded with sentence-transformers all-MiniLM-L6-v2
    (384-dim, fast on CPU) and stored in a FAISS IndexFlatIP over
    L2-normalised vectors — i.e. inner product == cosine similarity.
  * For grouping, each article is represented by the embedding of its
    headline + lead (first ~400 chars): the strongest event signal.
"""
from __future__ import annotations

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
        self.model = SentenceTransformer(model_name)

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
    """One vector per article: headline + lead paragraph."""
    texts = [(a["headline"] + ". " + a["text"][:400]) for a in articles]
    return embedder.embed(texts)
