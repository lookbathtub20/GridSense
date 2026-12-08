# GridSense Operator Control Room Console

React 18 + TypeScript (strict) + Vite + Tailwind CSS + TanStack Query frontend routed at `/` through `infra/nginx.conf`.

## Views

- **Operator Home & Operations Triage (`src/features/operations/`)**: Executive KPIs, complaint triage runner, deterministic priority breakdown, cited SOP steps, and one-click Human Approval Gate.
- **Anomaly Inbox (`src/features/anomalies/`)**: Ranked meter suspects table, feeder filter, 168h meter vs. peer-band chart, and field inspection feedback form.
- **Forecast Explorer (`src/features/forecast/`)**: 12-feeder peak summary cards, 24h GRU forecast curve, and rolling WAPE/RMSE baseline comparison.
- **Knowledge Assistant (`src/features/knowledge/`)**: SOP Q&A with clickable `[doc_title, page, chunk_id]` citations and explicit refusal states.
- **Platform Health & MLOps (`src/features/platform/`)**: Azurite Bronze blob stats, Silver/Gold ingestion & quarantine metrics, PSI drift badges, MLflow champion/challenger registry, and links to Grafana (`:3001`), MLflow (`:5000`), and Prometheus (`:9090`).

## Local Development & Build

```bash
cd console
npm install
npm run build
```
