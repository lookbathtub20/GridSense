# services/knowledge: GridSense Knowledge Assistant Microservice

Hybrid RAG microservice (Dense `sentence-transformers/all-MiniLM-L6-v2` + Sparse `rank_bm25` + Reciprocal Rank Fusion + Cross-Encoder Reranking `cross-encoder/ms-marco-MiniLM-L-6-v2`) over GridSense operational SOP PDFs.

## Ingestion

```bash
cd services/knowledge
python -m app.rag.ingest --docs-dir ../../data/raw/documents --index-dir ./index
```

- Parses all 9 SOP/Guide/Standard PDFs in `data/raw/documents/` (or `data/docs/`).
- Explicitly excludes superseded/obsolete SOP versions (`SOP-02_feeder_trip_response_v1.0_SUPERSEDED.pdf`) and keeps only current versions.
- Chunks by section/page with `doc_id`, `doc_title`, `version`, `section`, `page`, and `chunk_id` metadata.
- Builds both L2-normalized dense embeddings (`embeddings.npy`) and a BM25 index (`bm25_index.pkl`) alongside `chunks.json` and `index_manifest.json`.

## Endpoints

- `POST /api/v1/ask` (all authenticated roles) — returns grounded answers with exact `[doc_title, page X, chunk_id]` citations or refuses with `"Insufficient evidence in current SOPs..."` when the top Cross-Encoder score falls below threshold.
- `GET /api/v1/ask/stream` (all authenticated roles) — Server-Sent Events streaming answer + final citation payload.
- `GET /api/v1/documents` (`engineer`, `admin`) / `POST /api/v1/documents` (`admin`).
- `GET /health`, `GET /ready`, `GET /model-info`, `GET /metrics`.

## Tests

```bash
cd services/knowledge
pytest
```
