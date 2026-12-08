# Runbook entry

**Service:** `agent-api`  
**Owner:** Operations Agent squad

## How to tell it is unhealthy
- `GET /ready` returns `503` (database unreachable).
- `gridsense_agent_degraded_sources_total` increasing (one or more of `forecast`, `anomaly`, `knowledge`, `postgres` timing out `> 2.5s` or returning `5xx`).
- `POST /api/v1/triage/{run_id}/approve` returning `409` or `500`, or `triage_runs` stuck in `escalated` without supervisor action.

## First checks
1. `docker compose -f infra/docker-compose.yml logs agent-api`.
2. Check `/ready` on `forecast-api`, `anomaly-api`, `knowledge-api`, and `db`.
3. Inspect `GET /api/v1/runs/{run_id}` step trace and `audit_log` for `degraded_sources` or `injection_detected` flags.

## Recovery
1. If peer services are temporarily down, `agent-api` automatically continues in degraded mode (`degraded_sources` populated); restore the failing peer service and no `agent-api` restart is required.
2. If all crews in a zone are `dispatched`, verify crew availability in `public.crews` or specify an alternate `crew_id` in the approval payload.
3. `POST /api/v1/triage/{run_id}/approve` is idempotent by `run_id`; failed client retries can be safely re-sent without creating duplicate `dispatch_actions` rows.

## Escalation
Operations shift supervisor immediately for any `escalated` `P1_CRITICAL` life-safety run; Platform squad for database transaction errors.
