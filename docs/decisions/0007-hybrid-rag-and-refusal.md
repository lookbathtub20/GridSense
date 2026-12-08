# Decision record

**Title:** Hybrid RAG (Dense + BM25 + RRF + Cross-Encoder) and Refusal Policy  
**Squad / author:** Knowledge  
**Status:** accepted

## Context
Control-room operators and engineers need fast, verifiable answers from GridSense SOP PDFs (`GUIDE-01`, `SOP-01`..`SOP-06`, `STD-01`). One SOP (`SOP-02_feeder_trip_response_v1.0_SUPERSEDED.pdf`) is explicitly superseded by `v2.0`, and out-of-scope questions must never be answered with hallucinated rules.

## Options considered
1. Dense-only vector search without reranking.
2. BM25 keyword-only search.
3. Hybrid Dense (`sentence-transformers/all-MiniLM-L6-v2`) + Sparse BM25 (`rank_bm25`) fused with Reciprocal Rank Fusion (`k=60`) and reranked by `cross-encoder/ms-marco-MiniLM-L-6-v2`, with an explicit refusal threshold (`rerank_threshold=-1.5`) and superseded-version filtering at ingestion.

## Decision
Option 3. Ingestion filters out any SOP marked `SUPERSEDED`/`OBSOLETE`/`WITHDRAWN`/`RETIRED` and retains only the latest version per `doc_id`. Every non-refused response includes `[doc_title, page X, chunk_id]` citations; scores below `-1.5` return `refused=True` with `"Insufficient evidence in current SOPs to answer this question reliably."`.

## Consequences
Requires pre-caching HuggingFace models inside the `knowledge-api` Docker image for offline container startup. Any new SOP version added to `data/raw/documents/` requires running `python -m app.rag.ingest`.
