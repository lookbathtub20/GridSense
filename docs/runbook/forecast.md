# Runbook entry

**Service:** forecast-api (and `jobs.forecast_batch`)
**Owner:** Forecasting squad

## How to tell it is unhealthy
- `GET /ready` returns 503 (model not loaded or database unreachable); `/health` only says the process is alive.
- Responses with `"degraded": true`, or `source: "on_demand"` for a day the batch should have written (the batch did not run).
- HTTP 409 `insufficient_history` / `no_weather` / `no_data` for one or more feeders (upstream data gap or stale pipeline).
- `forecast_http_requests_total{status=~"5.."}` rising; latency histogram `forecast_http_request_seconds` above about 200 ms.
- `GET /api/v1/forecast/{id}/accuracy` showing WAPE above 5.5% for several days.
- Batch job exits non-zero; its JSON output lists `failed` feeders with a code.
- Log line `MLflow champion load failed ... using local artifacts` at startup: the service is on the bootstrap model; check `/model-info` source.

## First checks
1. `curl /ready` and `/model-info` (model version, source, loaded_at).
2. `docker compose logs forecast-api` (JSON logs carry `request_id`).
3. Check the Platform pipeline status: is `clean_load` fresh for the feeder? Are `weather` rows present for tomorrow?
4. `docker compose run --rm forecast-api python -m scripts.verify_artifacts /models/forecast/champion` to confirm the artifacts are intact.

## Recovery
1. Data gap: wait for or re-run the Platform ingest (idempotent), then `python -m jobs.forecast_batch --issue-date YYYY-MM-DD` (safe to repeat).
2. Bad model after a promotion: move the MLflow `champion` alias back to the previous version, restart or reload `forecast-api`, verify `/model-info` and `/ready`.
3. Database down: services return 503 on `/ready`; restore Postgres first, no forecast service restart needed.
4. Missing/corrupt artifacts: restore `models/forecast/champion/` from git or MLflow; the loader fails at startup on a shape or key mismatch.

## Escalation
Platform squad for pipeline, database or MLflow problems; Forecasting squad lead for model quality. Escalate if forecasts for tomorrow are not
available by the morning briefing time, or if a rollback does not restore `/ready`.
