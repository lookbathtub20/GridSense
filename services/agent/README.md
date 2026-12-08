# services/agent: GridSense Operations Triage Agent

Controlled 5-step agentic microservice turning outage complaints into evidence-backed, deterministically scored dispatch plans gated by mandatory human approval.

## 5-Step Workflow

1. **Structured Extraction (`app/services/extractor.py`)**: Prompt-injection hardened Pydantic extraction of `feeder_id`, `fault_type`, `location`, `meter_id`, and `safety_hazards` from untrusted complaint text.
2. **Bounded Tool Loop (`app/clients/peer_clients.py`, `app/services/triage_service.py`)**: Queries PostgreSQL (`feeders`, `outage_events`, `crews`), Forecast API, Anomaly API, and Knowledge API via typed `httpx` clients with strict timeouts (`<= 3.0s`) and graceful fallback (`degraded_sources` tracking).
3. **Deterministic Priority Scoring (`app/services/priority.py`)**: Pure-Python scoring (`P1_CRITICAL` to `P4_LOW`) based on safety hazards, critical facility/hospital feeder load, and outage overlap.
4. **Human Approval Gate (`app/repositories/agent_repo.py`)**: Persists proposed plan to `triage_runs` with `status="awaiting_approval"` (or `"escalated"` on life-safety hazards). Never dispatches a crew automatically.
5. **Idempotent Dispatch (`POST /api/v1/triage/{run_id}/approve`)**: Atomically writes `dispatch_actions` (unique per `run_id`) and updates `crews.status = 'dispatched'` on first approval; safely replays on retries.

## Endpoints

- `POST /api/v1/triage` (`operator`, `admin`)
- `GET /api/v1/runs`, `GET /api/v1/runs/{run_id}` (`operator`, `admin`)
- `POST /api/v1/triage/{run_id}/approve`, `POST /api/v1/runs/{run_id}/approve` (`operator`, `admin`)
- `POST /api/v1/briefing` (`operator`, `admin`)
- `GET /health`, `GET /ready`, `GET /model-info`, `GET /metrics`

## Tests

```bash
cd services/agent
pytest -v
```
