"""Hybrid RAG query engine: Dense + Sparse BM25 -> RRF -> Cross-Encoder Reranking -> Refusal."""
from __future__ import annotations

import json
from pathlib import Path
import pickle
from typing import Callable, Optional

import numpy as np
from rank_bm25 import BM25Okapi

from app.core.config import settings
from app.core.metrics import INDEX_CHUNKS, KNOWLEDGE_QUERIES, RERANK_SCORE_HIST
from app.rag.ingest import tokenize

REFUSAL_MESSAGE = "Insufficient evidence in current SOPs to answer this question reliably."


class HybridRagEngine:
    def __init__(
        self,
        index_dir: Path | str,
        embed_fn: Optional[Callable[[list[str]], np.ndarray]] = None,
        rerank_fn: Optional[Callable[[list[tuple[str, str]]], np.ndarray]] = None,
        rerank_threshold: Optional[float] = None,
    ) -> None:
        self.index_dir = Path(index_dir)
        self.manifest = json.loads((self.index_dir / "index_manifest.json").read_text(encoding="utf-8"))
        self.chunks: list[dict] = json.loads((self.index_dir / "chunks.json").read_text(encoding="utf-8"))
        self.embeddings = np.load(self.index_dir / "embeddings.npy").astype(np.float32)

        bm25_path = self.index_dir / "bm25_index.pkl"
        if bm25_path.exists():
            with bm25_path.open("rb") as fh:
                self.bm25 = pickle.load(fh)
        else:
            corpus_tokens = [
                c.get("tokens") or tokenize(f"{c['doc_title']} {c['text']}") for c in self.chunks
            ]
            self.bm25 = BM25Okapi(corpus_tokens)

        self._embed_model = None
        self._rerank_model = None
        self._embed_fn = embed_fn or self._default_embed
        self._rerank_fn = rerank_fn or self._default_rerank
        self.rerank_threshold = (
            settings.rerank_threshold if rerank_threshold is None else float(rerank_threshold)
        )

        INDEX_CHUNKS.labels(index_version=self.index_version).set(len(self.chunks))

    def _default_embed(self, texts: list[str]) -> np.ndarray:
        if self._embed_model is None:
            from sentence_transformers import SentenceTransformer

            self._embed_model = SentenceTransformer(
                self.manifest.get("embedding_model", settings.embedding_model)
            )
        emb = self._embed_model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(emb, dtype=np.float32)

    def _default_rerank(self, pairs: list[tuple[str, str]]) -> np.ndarray:
        if self._rerank_model is None:
            from sentence_transformers import CrossEncoder

            self._rerank_model = CrossEncoder(
                self.manifest.get("reranker_model", settings.reranker_model)
            )
        scores = self._rerank_model.predict(pairs, show_progress_bar=False)
        return np.asarray(scores, dtype=np.float32)

    @property
    def index_version(self) -> str:
        return str(self.manifest.get("index_version", settings.index_version))

    @property
    def documents(self) -> list[dict]:
        return list(self.manifest.get("documents", []))

    def _matches_filters(self, chunk: dict, filters: Optional[dict]) -> bool:
        if not filters:
            return True
        for key, val in filters.items():
            if val is None or val == "":
                continue
            if str(chunk.get(key, "")).lower() != str(val).lower():
                return False
        return True

    def ask(self, question: str, filters: Optional[dict] = None) -> dict:
        q_clean = question.strip()
        eligible_indices = [
            i for i, c in enumerate(self.chunks) if self._matches_filters(c, filters)
        ]
        if not eligible_indices:
            KNOWLEDGE_QUERIES.labels(refused="true").inc()
            return {
                "answer": REFUSAL_MESSAGE,
                "refused": True,
                "reason": "No SOP chunks match the requested metadata filters.",
                "citations": [],
                "index_version": self.index_version,
            }

        # 1. Dense retrieval (cosine similarity on normalized embeddings)
        q_emb = self._embed_fn([q_clean])[0]
        dense_sims = self.embeddings @ q_emb
        dense_ranked = sorted(
            eligible_indices, key=lambda idx: float(dense_sims[idx]), reverse=True
        )[: settings.top_k_dense]

        # 2. Sparse BM25 retrieval
        q_tokens = tokenize(q_clean)
        bm25_scores = (
            self.bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(self.chunks), dtype=float)
        )
        bm25_ranked = sorted(
            [i for i in eligible_indices if bm25_scores[i] > 0],
            key=lambda idx: float(bm25_scores[idx]),
            reverse=True,
        )[: settings.top_k_bm25]

        # 3. Reciprocal Rank Fusion (RRF)
        rrf_scores: dict[int, float] = {}
        for rank, idx in enumerate(dense_ranked, 1):
            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (settings.rrf_k + rank)
        for rank, idx in enumerate(bm25_ranked, 1):
            rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (settings.rrf_k + rank)

        fused_indices = sorted(
            rrf_scores.keys(), key=lambda idx: rrf_scores[idx], reverse=True
        )[: settings.top_k_rerank]

        if not fused_indices:
            KNOWLEDGE_QUERIES.labels(refused="true").inc()
            return {
                "answer": REFUSAL_MESSAGE,
                "refused": True,
                "reason": "No relevant candidates found in current SOPs.",
                "citations": [],
                "index_version": self.index_version,
            }

        # 4. Cross-Encoder Reranking
        pairs = [
            (q_clean, f"{self.chunks[idx]['doc_title']} | {self.chunks[idx]['text']}")
            for idx in fused_indices
        ]
        rerank_scores = self._rerank_fn(pairs)

        ranked_candidates = sorted(
            zip(fused_indices, rerank_scores),
            key=lambda item: float(item[1]),
            reverse=True,
        )
        _, top_score = ranked_candidates[0]
        top_score_f = float(top_score)
        RERANK_SCORE_HIST.observe(top_score_f)

        # 5. Confidence threshold refusal
        if top_score_f < self.rerank_threshold:
            KNOWLEDGE_QUERIES.labels(refused="true").inc()
            return {
                "answer": REFUSAL_MESSAGE,
                "refused": True,
                "reason": (
                    f"Top reranker score ({top_score_f:.2f}) below confidence threshold "
                    f"({self.rerank_threshold:.2f})."
                ),
                "citations": [],
                "index_version": self.index_version,
            }

        # 6. Grounded answer with exact [doc_title, page, chunk_id] citations
        selected = [
            (idx, float(sc))
            for idx, sc in ranked_candidates[: settings.top_k_citations]
            if float(sc) >= self.rerank_threshold and float(sc) >= (top_score_f - 4.0)
        ]

        citations = []
        answer_parts = []
        for idx, sc in selected:
            c = self.chunks[idx]
            citations.append(
                {
                    "document": c["document"],
                    "doc_title": c["doc_title"],
                    "section": c["section"],
                    "page": int(c["page"]),
                    "chunk_id": c["chunk_id"],
                    "score": round(sc, 4),
                    "snippet": c["snippet"],
                }
            )
            answer_parts.append(
                f"{c['snippet']} [{c['doc_title']}, page {c['page']}, {c['chunk_id']}]"
            )

        KNOWLEDGE_QUERIES.labels(refused="false").inc()
        return {
            "answer": " ".join(answer_parts),
            "refused": False,
            "reason": None,
            "citations": citations,
            "index_version": self.index_version,
        }
