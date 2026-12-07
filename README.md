# GridSense: integrated capstone starter

Five squads build one product: a control-room platform for an electricity distribution utility.
This folder is the starting skeleton. It contains structure, contracts, data and instructions. It does not contain solutions.

## Read in this order
1. `docs/GridSense_Capstone_Project_Brief.pdf` : the full brief (architecture, flows, algorithms, standards, evaluation).
2. The `README.md` inside the folder your squad owns (see the table below).
3. `contracts/` : the shared tables, conventions and starter API specifications every squad must respect.
4. `data/README.md` and `data/DATA_CARD.md` : what data you have and what it is not.

## Who owns what
| Squad | Concept | Works in | Brief section |
|---|---|---|---|
| Platform and MLOps | MLOps, data engineering, DevOps | `services/platform/`, `infra/`, `contracts/`, `tests/integration/`, shell of `console/` | 8.1 |
| Anomaly Intelligence | Machine learning | `services/anomaly/`, `console/src/features/anomalies/` | 8.2 |
| Forecasting | Deep learning | `services/forecast/`, `console/src/features/forecast/` | 8.3 |
| Knowledge | GenAI and RAG | `services/knowledge/`, `console/src/features/knowledge/` | 8.4 |
| Operations Agent | Agentic AI | `services/agent/`, `console/src/features/operations/` | 8.5 |

## Folder map
```
contracts/          shared tables, conventions, starter OpenAPI specs
data/               raw data and documents supplied by the programme (read only)
services/<name>/    one FastAPI service per squad (you create the code)
console/            one React application, one panel per squad
infra/              Docker Compose, gateway and CI/CD (Platform builds it)
tests/integration/  end-to-end scenarios the whole system must pass
docs/               brief, templates for decisions, model cards, runbooks
```

## Rules that apply to everyone
- FastAPI for every service, React with TypeScript for the console, PostgreSQL as the shared store, Docker and Compose, GitHub with pull requests.
- Work on branches. Reach `main` only through reviewed pull requests with passing checks.
- Never commit secrets. Copy `.env.example` to `.env` and keep `.env` out of git.
- Services talk to each other only through their documented APIs and the shared tables.
- Nothing in `data/` is edited in place. Cleaned data is produced by the pipeline, not by hand.
- Every squad documents its decisions (templates in `docs/`).

## What is deliberately not provided
No Dockerfiles, Compose file, CI workflows, model code, API code or UI code. Building those is the work being assessed.
