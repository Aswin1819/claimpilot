"""Hybrid retrieval: BM25 keywords + dense vectors, fused with Reciprocal Rank Fusion, then reranked.

Why hybrid?
  * Keyword search (BM25) is exact: "AHI", "PO2", "pack-years", "E0601" must match literally.
  * Dense vectors catch paraphrase: "blood oxygen too low" ~ "arterial oxygen saturation at or below 88%".
  * Neither wins alone on policy text, so we fuse their *ranks* (RRF), which needs no score
    calibration between the two systems.
Then a cross-encoder reranker reads (query, passage) pairs together and reorders the short list.

The same machinery searches two corpora: policy clauses (for clause citations) and patient
facts (to pick which evidence the LLM sees for each criterion).
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import numpy as np

from .config import settings

log = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
STOP = set(
    "the a an of to and or in on for with by is are be as at that this from any must if has have was were which who it its not".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOP]


# --------------------------------------------------------------------------- BM25
class BM25:
    """Okapi BM25, written out so it can be read in one sitting (k1, b are the usual defaults)."""

    def __init__(self, docs: Sequence[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tokens = [tokenize(d) for d in docs]
        self.doc_len = np.array([len(t) for t in self.tokens], dtype=float)
        self.avgdl = float(self.doc_len.mean()) if len(docs) else 0.0
        df: Counter[str] = Counter()
        for toks in self.tokens:
            df.update(set(toks))
        n = len(docs)
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}
        self.tf = [Counter(t) for t in self.tokens]

    def scores(self, query: str) -> np.ndarray:
        q = tokenize(query)
        out = np.zeros(len(self.tokens))
        for i, tf in enumerate(self.tf):
            s = 0.0
            for term in q:
                if term not in tf:
                    continue
                f = tf[term]
                s += (
                    self.idf[term]
                    * f
                    * (self.k1 + 1)
                    / (f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl))
                )
            out[i] = s
        return out


# --------------------------------------------------------------------------- embedders
class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class HashEmbedder:
    """Dependency-free fallback: hashed word + character-trigram features, L2-normalised.

    Not semantic, but deterministic and offline, so tests and CI never download a model.
    """

    name = "hash-ngram-512"
    dim = 512

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        mat = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            toks = tokenize(t)
            feats = toks + [w[j : j + 3] for w in toks for j in range(max(1, len(w) - 2))]
            for f in feats:
                h = int(hashlib.md5(f.encode()).hexdigest()[:8], 16)
                mat[i, h % self.dim] += 1.0 if (h >> 31) & 1 else -1.0
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        return mat / np.where(norms == 0, 1, norms)


class FastEmbedder:
    """BAAI/bge-small-en-v1.5 via fastembed (ONNX, CPU, ~67 MB downloaded once)."""

    name = "BAAI/bge-small-en-v1.5"
    dim = 384

    def __init__(self):
        from fastembed import TextEmbedding

        self.model = TextEmbedding(self.name)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        return np.array(list(self.model.embed(list(texts))), dtype=np.float32)


_model_lock = threading.Lock()  # judge calls run in threads; load each model only once


@lru_cache(maxsize=1)
def _get_embedder() -> Embedder:
    if settings.embedder == "fastembed":
        try:
            return FastEmbedder()
        except Exception as e:  # noqa: BLE001 - offline or package missing: degrade, but say so loudly
            log.warning("fastembed unavailable (%s: %s); falling back to the hash embedder", e.__class__.__name__, e)
    return HashEmbedder()


def get_embedder() -> Embedder:
    with _model_lock:
        return _get_embedder()


get_embedder.cache_clear = _get_embedder.cache_clear  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- rerankers
class Reranker(Protocol):
    name: str

    def rerank(self, query: str, passages: Sequence[str]) -> np.ndarray: ...


class NoReranker:
    name = "none"

    def rerank(self, query: str, passages: Sequence[str]) -> np.ndarray:
        return -np.arange(len(passages), dtype=float)  # keep fused order


class CrossEncoderReranker:
    name = "Xenova/ms-marco-MiniLM-L-6-v2"

    def __init__(self):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model = TextCrossEncoder(self.name)

    def rerank(self, query: str, passages: Sequence[str]) -> np.ndarray:
        return np.array(list(self.model.rerank(query, list(passages))), dtype=float)


@lru_cache(maxsize=1)
def _get_reranker() -> Reranker:
    if settings.reranker == "fastembed":
        try:
            return CrossEncoderReranker()
        except Exception as e:  # noqa: BLE001 - same: degrade to no reranking, loudly
            log.warning("cross-encoder unavailable (%s); reranking disabled", e.__class__.__name__)
    return NoReranker()


def get_reranker() -> Reranker:
    with _model_lock:
        return _get_reranker()


get_reranker.cache_clear = _get_reranker.cache_clear  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- hybrid index
def rrf(rankings: Sequence[Sequence[int]], k: int = 60) -> dict[int, float]:
    """Reciprocal Rank Fusion: score(d) = sum over rankers of 1 / (k + rank_of_d)."""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, idx in enumerate(ranking):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return fused


@dataclass
class Hit:
    index: int
    bm25_rank: int | None
    dense_rank: int | None
    fused: float
    rerank: float | None = None


class HybridIndex:
    """In-memory hybrid index over a list of texts.

    The dense half can be served by Postgres/pgvector instead (see store.py); this class is the
    reference implementation and what tests use.
    """

    def __init__(self, texts: Sequence[str], embedder: Embedder | None = None, vectors: np.ndarray | None = None):
        self.texts = list(texts)
        self.bm25 = BM25(self.texts)
        self.embedder = embedder or get_embedder()
        self.vectors = (
            vectors
            if vectors is not None
            else (self.embedder.embed(self.texts) if self.texts else np.zeros((0, self.embedder.dim)))
        )

    def dense_ranking(self, query: str, candidates: np.ndarray) -> list[int]:
        qv = self.embedder.embed([query])[0]
        sims = self.vectors[candidates] @ qv
        return [int(candidates[i]) for i in np.argsort(-sims)]

    def search(
        self,
        query: str,
        k: int = 5,
        pool: int = 20,
        mask: np.ndarray | None = None,
        reranker: Reranker | None = None,
        rerank_texts: Sequence[str] | None = None,
        dense_ranking: list[int] | None = None,
    ) -> list[Hit]:
        """`dense_ranking` lets a caller supply the vector half from elsewhere (pgvector)."""
        if not self.texts:
            return []
        candidates = np.arange(len(self.texts)) if mask is None else np.flatnonzero(mask)
        if len(candidates) == 0:
            return []
        bm = self.bm25.scores(query)[candidates]
        bm_rank = [int(candidates[i]) for i in np.argsort(-bm) if bm[i] > 0][:pool]
        dn_rank = (dense_ranking if dense_ranking is not None else self.dense_ranking(query, candidates))[:pool]
        fused = rrf([bm_rank, dn_rank])
        top = sorted(fused, key=lambda i: -fused[i])[:pool]
        hits = [
            Hit(i, bm_rank.index(i) if i in bm_rank else None, dn_rank.index(i) if i in dn_rank else None, fused[i])
            for i in top
        ]
        if reranker is not None and hits:
            texts = rerank_texts or self.texts
            scores = reranker.rerank(query, [texts[h.index] for h in hits])
            for h, s in zip(hits, scores, strict=True):
                h.rerank = float(s)
            if isinstance(reranker, NoReranker):
                return hits[:k]
            # Fuse the reranker's order with the hybrid order (RRF again) instead of letting it
            # override: the off-the-shelf MS MARCO cross-encoder was trained on web search, and on
            # policy text it alone LOWERED clause recall@3 (100% -> 94.7%, see evals/report.md).
            by_rerank = [h.index for h in sorted(hits, key=lambda h: -h.rerank)]
            final = rrf([[h.index for h in hits], by_rerank])
            hits.sort(key=lambda h: -final[h.index])
        return hits[:k]
