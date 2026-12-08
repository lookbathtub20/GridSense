# Forecast service (Forecasting squad)

Hourly feeder load forecast: global GRU (165k parameters) with a direct 24-hour output, served with FastAPI.
Forecast for IST day D is issued at 23:00 IST on D-1. Model card: `docs/model_cards/forecast.md`. Decisions: `docs/decisions/0001..0006`.

## Layout
    app/            FastAPI service (api/v1, schemas, services, repositories, ml, core)
    jobs/           forecast_batch.py (scheduled, idempotent upsert into `forecasts`)
    scripts/        verify_artifacts.py, register_model.py, seed_dev_db.py (dev only)
    training/       colab_training_pipeline.py (exact code that produced the champion model)
    dev_data/       cleaned load/weather exported from Colab, for local runs before Platform tables exist (do not rely on it in CI)
    tests/          API, inference, artifact and train/serve parity tests
    ../../models/forecast/champion/   gru_forecaster.pt + config.json (+ metrics.json, golden samples)

## Run locally
    pip install torch==2.4.1 && pip install -r requirements-dev.txt
    python -m scripts.verify_artifacts ../../models/forecast/champion      # weights + config consistent?
    pytest -q
    # local database without the Platform stack:
    docker run -d --name gs-db -e POSTGRES_PASSWORD=dev -e POSTGRES_DB=gridsense -p 5432:5432 postgres:16
    export DATABASE_URL=postgresql+psycopg2://postgres:dev@localhost:5432/gridsense JWT_SECRET=dev
    python -m scripts.seed_dev_db --create-schema
    export ARTIFACT_DIR=../../models/forecast/champion
    uvicorn app.main:app --reload            # then GET /ready, /model-info, /api/v1/forecast/summary (Bearer token needed)
    python -m jobs.forecast_batch --issue-date 2024-09-30 --backfill-days 7     # fills `forecasts`; then try /accuracy?window=7d

## Endpoints
GET /api/v1/forecast/{feeder_id}?horizon=24 | GET /api/v1/forecast/summary[?day=YYYY-MM-DD] | GET /api/v1/forecast/{feeder_id}/accuracy?window=7d
GET /health /ready /model-info /metrics. Errors use {"code","message","request_id"}.

## Model artifacts
`gru_forecaster.pt` (weights) and `config.json` (architecture sizes, scaling parameters, feeder order, version) must come from the same run.
Services load the MLflow `champion` alias if MLFLOW_TRACKING_URI is set, else ARTIFACT_DIR. Register with
`python -m scripts.register_model ../../models/forecast/champion --alias champion` (first model only; later ones go in as `challenger`).

## Retraining
Re-run `training/colab_training_pipeline.py` in Colab, export, verify, register as challenger; the Platform gate decides promotion (decision 0006).
