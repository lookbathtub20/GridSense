# Runbook entry

**Service:** `platform-api`, `db`, `azurite`, `mlflow`, `prometheus`, `grafana`, `gateway`  
**Owner:** Platform and MLOps squad

## How to tell it is unhealthy
- `GET http://localhost:8080/health` or `GET http://localhost:8080/ready` returns non-200 or `503`.
- `GET /api/v1/platform/pipeline-status` reports `pending` runs or rising `rows_quarantined`.
- `GET /api/v1/platform/drift` shows `status: "major_drift"` (`PSI >= 0.25`) on `load_kw` or `temp_c`.
- Prometheus (`http://localhost:9090/targets`) shows any target (`platform-api`, `anomaly-api`, `forecast-api`, `knowledge-api`, `agent-api`) as `DOWN`.

## First checks
1. `docker compose -f infra/docker-compose.yml ps` and `docker compose -f infra/docker-compose.yml logs platform-api gateway`.
2. Verify PostgreSQL health (`pg_isready -U gridsense -d gridsense`) and Azurite port `10000`.
3. Inspect `quarantine_rows` and `bronze.blob_manifest` in PostgreSQL for failed/duplicate ingestions.

## Recovery
1. Restart failed infra dependency first (`db`, `azurite`, or `mlflow`), then restart `platform-api` and `gateway`.
2. Re-run medallion ingestion (idempotent via `ON CONFLICT` and SHA-256 blob manifest deduplication).
3. If `gateway` fails Nginx config reload, validate `infra/nginx.conf` with `docker compose exec gateway nginx -t`.

## Escalation
Escalate to Platform and MLOps squad lead if Postgres volume corruption occurs or multiple services fail `/ready` after container restart.
