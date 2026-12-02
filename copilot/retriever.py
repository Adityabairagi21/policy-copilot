"""Hybrid retrieval: dense (MiniLM) + sparse (BM25), merged with reciprocal-rank fusion.

Why hybrid: policy questions mix paraphrase ("how long can I stay home after my baby")
with exact tokens that embeddings blur ("L5", "Tier 2", "P1", "INR 3,000"). BM25 catches
the second kind, dense catches the first. RRF needs no score calibration between them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Okapi

from . import config
from .ingest import Chunk

TOKEN = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
STOP = set("a an the of to in on for and or is are be can i my me we our do does how what when which who much many per with at by from it this that as".split())


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@dataclass
class Hit:
    chunk: Chunk
    score: float        # fused RRF score (for ranking)
    dense: float        # cosine similarity of this chunk to the query
    rank_dense: int | None
    rank_sparse: int | None


@lru_cache(maxsize=1)
def _model(name: str):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(name, device="cpu")


class HybridRetriever:
    def __init__(self, chunks: list[Chunk], model_name: str = config.EMBED_MODEL):
        if not chunks:
            raise ValueError("cannot build an index with no chunks")
        self.chunks = chunks
        self.model_name = model_name
        texts = [c.index_text() for c in chunks]
        self.bm25 = BM25Okapi([tokenize(t) for t in texts])
        self.emb = self._encode(texts)

    def _encode(self, texts: list[str]) -> np.ndarray:
        return np.asarray(_model(self.model_name).encode(
            texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False), dtype=np.float32)

    def search(self, query: str, k: int = config.TOP_K, pool: int = 20) -> list[Hit]:
        q = self._encode([query])[0]
        dense = self.emb @ q
        sparse = self.bm25.get_scores(tokenize(query))

        d_order = np.argsort(-dense)[:pool]
        s_order = [i for i in np.argsort(-sparse)[:pool] if sparse[i] > 0]
        d_rank = {int(i): r for r, i in enumerate(d_order)}
        s_rank = {int(i): r for r, i in enumerate(s_order)}

        fused: dict[int, float] = {}
        for i, r in d_rank.items():
            fused[i] = fused.get(i, 0) + 1 / (config.RRF_K + r + 1)
        for i, r in s_rank.items():
            fused[i] = fused.get(i, 0) + 1 / (config.RRF_K + r + 1)

        best = sorted(fused, key=lambda i: -fused[i])[:k]
        return [Hit(self.chunks[i], fused[i], float(dense[i]), d_rank.get(i), s_rank.get(i)) for i in best]

    def search_dense_only(self, query: str, k: int = config.TOP_K) -> list[Chunk]:
        q = self._encode([query])[0]
        return [self.chunks[i] for i in np.argsort(-(self.emb @ q))[:k]]

    def search_sparse_only(self, query: str, k: int = config.TOP_K) -> list[Chunk]:
        s = self.bm25.get_scores(tokenize(query))
        return [self.chunks[i] for i in np.argsort(-s)[:k]]

    def max_dense(self, query: str) -> float:
        q = self._encode([query])[0]
        return float((self.emb @ q).max())
