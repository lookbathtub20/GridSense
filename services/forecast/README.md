# services/forecast: Forecasting squad

**Concept:** Deep learning (time series)  
**Brief section:** 8.3

## Mission
Predict each feeder's load for every hour of the next day, and show honestly how it compares with simpler alternatives.

## Data you use
Cleaned `clean_load`, `weather`, `holidays`, `outage_events`. Until then, explore `data/raw/`.

## Endpoints you must expose
(Starter specification: `contracts/api/forecast.yaml`. Every service also exposes `/health`, `/ready` and `/model-info`.)
- `GET /api/v1/forecast/{feeder_id}?horizon=24`
- `GET /api/v1/forecast/summary`
- `GET /api/v1/forecast/{feeder_id}/accuracy?window`

## What you build
- Baselines (naive and a simple regression) on the same test
- A deep sequence model with documented windowing, scaling and split
- Rolling-origin evaluation and written error analysis by hour, weekday, holiday and feeder
- Scheduled forecast job writing `forecasts` with the model version
- Model card, retraining rule
- Forecast Explorer panel in `console/src/features/forecast/`

## Your choices (justify each in a decision record)
Architecture, window length, features, loss, training settings.

## What you must not do
- Fit scalers on anything but training data
- Shuffle time series data across the split
- Ignore how outages and gaps appear in the history

## Standards that apply
Section 6 (FastAPI) and Section 7 (React) of the brief. Definition of done: Section 9.3. Evaluation criteria: Section 11.

## Suggested layout
```
services/forecast/
  app/ (main.py, api/v1/, schemas/, services/, repositories/, core/)
  tests/
  Dockerfile
  pyproject.toml
  README.md   (replace this file with your own once you start)
```
