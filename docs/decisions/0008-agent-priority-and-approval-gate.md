# Decision record

**Title:** Deterministic Agent Priority Scoring and Mandatory Human Approval Gate  
**Squad / author:** Operations Agent  
**Status:** accepted

## Context
Complaint text arrives from untrusted channels (call center, app, WhatsApp, email) and can contain prompt-injection attempts or ambiguous claims. Dispatching field crews directly from LLM output risks unsafe or unauthorized actions.

## Options considered
1. Let an LLM prompt choose priority tiers and invoke crew dispatch tools autonomously.
2. Separate structured extraction (with prompt-injection sanitization) from deterministic Python priority scoring (`P1_CRITICAL`–`P4_LOW`) and enforce a mandatory human approval gate (`triage_runs` + idempotent `dispatch_actions`).

## Decision
Option 2. Priority is computed deterministically in `app/services/priority.py` from safety hazard flags, critical facility/hospital feeder impact, SOP-05 forecast load thresholds (`80%`/`95%`), and active outage overlap. `POST /api/v1/triage` never mutates `crews.status`; crew dispatch occurs only upon human approval via `POST /api/v1/triage/{run_id}/approve` with `UNIQUE(run_id)` idempotency in `dispatch_actions`.

## Consequences
Adds a human review step before crew movement (with immediate `escalated` status flagging on life-safety hazards so supervisors act first). Peer calls (`forecast-api`, `anomaly-api`, `knowledge-api`) use strict `<= 3.0s` timeouts and record `degraded_sources` when any dependency fails.
