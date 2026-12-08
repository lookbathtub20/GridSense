# Model, index or prompt card

**Name and version:** GridSense Knowledge Hybrid RAG Index, `hybrid-rag-v1`  
**Squad:** Knowledge  
**Purpose and intended users:** Grounded SOP question-answering with exact `[doc_title, page, chunk_id]` citations for control-room operators, engineers, planners, and admins (`POST /api/v1/ask`, `GET /api/v1/ask/stream`). Must refuse when evidence is insufficient rather than extrapolating.

## Data
Nine fictional utility training PDFs in `data/raw/documents/` (`GUIDE-01`, `SOP-01`–`SOP-06`, `STD-01`). During ingestion (`python -m app.rag.ingest`), `SOP-02_feeder_trip_response_v1.0_SUPERSEDED.pdf` is explicitly excluded, yielding 8 active current documents and 37 section/page-aware chunks.

## Method
1. **Dense retrieval:** `sentence-transformers/all-MiniLM-L6-v2` L2-normalized embeddings (`embeddings.npy`), top-12 cosine similarity.
2. **Sparse retrieval:** `rank_bm25.BM25Okapi` (`bm25_index.pkl`), top-12 lexical matches.
3. **Fusion & Reranking:** Reciprocal Rank Fusion (`k=60`, top-8 candidates) followed by `cross-encoder/ms-marco-MiniLM-L-6-v2`.
4. **Refusal Gate:** Queries with top Cross-Encoder logit `< -1.5` (`rerank_threshold`) return `refused=True`, `citations=[]`, and `"Insufficient evidence in current SOPs to answer this question reliably."`.

## Evaluation
Automated tests in `services/knowledge/tests/test_knowledge.py` plus live Cross-Encoder verification across the 9 SOP PDFs: in-scope queries (`SOP-02`, `SOP-05`, `SOP-03`) scored `7.5985`, `7.9917`, and `0.315` (`refused=False`, exact chunk citations); out-of-scope queries scored `-11.09` to `-11.29` (`refused=True`).

## Limits and failure modes
- Extractive grounded synthesis returns top reranked SOP snippets with citations rather than free-form generative rewrites, minimizing hallucination at the cost of terse prose.
- Reranker threshold (`-1.5`) is calibrated for `cross-encoder/ms-marco-MiniLM-L-6-v2`; changing reranker models requires recalibration.
- Document instructions inside PDFs are never executed as commands; only current SOP versions are indexed.

## Operation
Pre-cached HF models in Docker image (`HF_HOME=/app/.cache/huggingface`); index persisted on `knowledge_index` volume (`/app/index`) and auto-built on startup if absent. Tracked via Prometheus `gridsense_knowledge_queries_total{refused}` and `gridsense_knowledge_rerank_score`. Roll back by rebuilding index from the prior SOP set or adjusting `RERANK_THRESHOLD`.
