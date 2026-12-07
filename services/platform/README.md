# services/platform: Platform and MLOps squad

**Concept:** MLOps, data engineering, DevOps  
**Brief section:** 8.1

## Mission
Make everything else possible and trustworthy: clean and load the data, run the pipelines, issue identities, manage models, monitor, and deliver all services.

## Data you use
All of `data/raw/` (it is the only squad that reads raw files directly).

## Endpoints you must expose
(Starter specification: `contracts/api/platform.yaml`. Every service also exposes `/health`, `/ready` and `/model-info`.)
- `POST /api/v1/auth/login`, `GET /api/v1/auth/me`
- `GET /api/v1/platform/pipeline-status`, `/platform/drift`, `/platform/models`

## What you build
- Validation and cleaning pipeline with quarantine, run through an orchestrator, safe to retry
- Loaded shared database from `contracts/tables.sql` (with migrations)
- Data quality report for the other squads (`docs/templates/data_quality_report.md`)
- Auth, roles and the gateway
- MLflow tracking and registry, a written and tested model gate, rollback
- Drift and error monitoring with dashboards and at least one alert
- Compose stack, CI/CD, integration test suite (in `infra/` and `tests/integration/`)
- The React shell, Operator Home and Platform Health panels in `console/`

## Your choices (justify each in a decision record)
Orchestrator, monitoring stack, migration tool, gateway software, cleaning rules and thresholds.

## What you must not do
- Edit files in `data/raw/` by hand
- Silently drop or zero-fill bad data (quarantine it with a reason)
- Tag images `latest`
- Commit secrets

## First deliverable the other squads wait for
Cleaned tables loaded in the database and a short data quality report. Publish stubs of the shared services early so nobody is blocked.

## Standards that apply
Section 6 (FastAPI) and Section 7 (React) of the brief. Definition of done: Section 9.3. Evaluation criteria: Section 11.

## Suggested layout
```
services/platform/
  app/ (main.py, api/v1/, schemas/, services/, repositories/, core/)
  tests/
  Dockerfile
  pyproject.toml
  README.md   (replace this file with your own once you start)
```
