# console: the React application

One application, one panel per squad. React with TypeScript (strict), built with Vite.

| Panel | Owner | Folder |
|---|---|---|
| Shell, Operator Home, Platform Health | Platform | `src/app/`, `src/features/platform/` |
| Anomaly Inbox | Anomaly | `src/features/anomalies/` |
| Forecast Explorer | Forecast | `src/features/forecast/` |
| Knowledge Assistant | Knowledge | `src/features/knowledge/` |
| Operations Console | Agent | `src/features/operations/` |

Shared pieces (`src/api/` typed client, `src/shared/` components) are owned by Platform, and any squad may propose changes by pull request.
Read Section 7 of the brief. Every view must handle loading, error, empty and degraded states.
