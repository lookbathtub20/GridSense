# services/agent: Operations Agent squad

**Concept:** Agentic AI  
**Brief section:** 8.5

## Mission
Turn free-text outage complaints into prioritised, evidence-backed plans that a named human approves. The language model proposes. Typed code, permissions and a human decide.

## Data you use
`complaints`, `outage_events`, `crews`, `feeders`, `meters` (loaded by Platform), plus the Anomaly, Forecast and Knowledge APIs as tools. Use `complaints_labelled_examples.csv` to understand the categories.

## Endpoints you must expose
(Starter specification: `contracts/api/agent.yaml`. Every service also exposes `/health`, `/ready` and `/model-info`.)
- `POST /api/v1/triage`
- `GET /api/v1/runs`, `GET /api/v1/runs/{run_id}`, `POST /api/v1/runs/{run_id}/approve`
- `POST /api/v1/briefing`

## What you build
- Tools with schemas, permissions, timeouts and audit entries
- Agent loop with budgets and an approval gate
- Priority function in code, with tests
- Degraded behaviour when any dependency is down
- Scenario suite of at least 30 cases that you write, including ambiguous, conflicting and hostile ones
- Operations Console panel in `console/src/features/operations/`

## Your choices (justify each in a decision record)
Agent framework or none, model, prompts, scoring weights (justified).

## What you must not do
- Perform any real action without approval
- Let complaint text change the tools or permissions available
- Decide priority inside the prompt

## Standards that apply
Section 6 (FastAPI) and Section 7 (React) of the brief. Definition of done: Section 9.3. Evaluation criteria: Section 11.

## Suggested layout
```
services/agent/
  app/ (main.py, api/v1/, schemas/, services/, repositories/, core/)
  tests/
  Dockerfile
  pyproject.toml
  README.md   (replace this file with your own once you start)
```
