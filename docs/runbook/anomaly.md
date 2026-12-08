# Runbook entry

**Service:** `anomaly-api` (and `python -m app.ml.pipeline`)  
**Owner:** Anomaly Intelligence squad

## How to tell it is unhealthy
- `GET /ready` returns `503` (database unreachable).
- `GET /api/v1/anomalies` returns `model_version: "none"` with empty `items` (no scoring run in `public.anomaly_scores`).
- `gridsense_http_errors_total{service="anomaly"}` or `5xx` error rate spikes in Prometheus/Grafana.

## First checks
1. Check `GET /ready` and `GET /model-info` on `anomaly-api`.
2. Inspect `docker compose -f infra/docker-compose.yml logs anomaly-api`.
3. Verify `public.meters`, `public.meter_readings`, and `public.anomaly_scores` row counts in PostgreSQL.

## Recovery
1. If `public.anomaly_scores` is empty, run `docker compose run --rm anomaly-api python -m app.ml.pipeline` after Platform ingestion finishes.
2. If MLflow is down during batch scoring, the pipeline fails soft and still writes `model.joblib` / `model_metadata.json` and PostgreSQL scores.
3. Roll back a bad scoring run by deleting the faulty `run_id` from `public.anomaly_scores` or re-running scoring with the previous model parameters.

## Escalation
Platform squad for database/MLflow outages; Anomaly squad lead if Precision@25 or PR-AUC drops sharply after new inspection labels.
