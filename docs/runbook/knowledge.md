# Runbook entry

**Service:** `knowledge-api` (and `python -m app.rag.ingest`)  
**Owner:** Knowledge squad

## How to tell it is unhealthy
- `GET /ready` returns `503` (`Knowledge RAG index not loaded` — missing `index_manifest.json` or zero chunks).
- `GET /model-info` shows `SOP-02_feeder_trip_response_v1.0_SUPERSEDED.pdf` in `active_documents` instead of `excluded_documents`.
- `gridsense_knowledge_queries_total{refused="true"}` surges unexpectedly for valid SOP questions.

## First checks
1. `curl http://localhost:8080/api/v1/documents` (as `engineer`/`admin`) or `GET /model-info` directly on `knowledge-api` to verify active vs. excluded SOP counts (expected: `8` active, `1` excluded, `37` chunks).
2. `docker compose -f infra/docker-compose.yml logs knowledge-api`.
3. Check volume `/data/docs` mount and `/app/index` permissions.

## Recovery
1. Rebuild the Hybrid index: `docker compose exec knowledge-api python -m app.rag.ingest --docs-dir /data/docs --index-dir /app/index` and restart `knowledge-api`.
2. If refusal rate is too strict after SOP updates, verify `RERANK_THRESHOLD` (default `-1.5`) and inspect `gridsense_knowledge_rerank_score` histogram in Prometheus.

## Escalation
Knowledge squad lead if superseded SOPs appear in answers or Cross-Encoder model loading fails at container startup.
