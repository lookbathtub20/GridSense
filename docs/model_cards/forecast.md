# Model card

**Name and version:** GridSense feeder load forecaster, `gru-d0f6d74b4d5f` (weights sha256 prefix `a1af6095ef773175`)
**Squad:** Forecasting
**Purpose and intended users:** Hourly load forecast for the next IST day for each of 12 feeders. Used by control-room operators (tomorrow's peak) and
network planners (accuracy tracking). Not for real-time dispatch, protection settings or any individual consumer.

## Data
Synthetic training data (see `data/DATA_CARD.md`): hourly feeder load and zone weather, Jan 2023 to Sep 2024, plus the illustrative holiday calendar
extended with guessed Oct-Dec 2024 dates (to be verified). Cleaning: decisions 0001 and 0005 (gaps up to 2 h filled and flagged, impossible values removed,
units normalised). Trained on data through 31 Aug 2024; September 2024 is the fixed holdout. Oct-Dec 2024 is unseen.

## Method
Global 2-layer GRU (hidden 96) with feeder embedding and a direct 24-hour output head; 168 h history; known-future weather and calendar inputs;
Huber loss, AdamW, gradient clipping 1.0, early stopping on validation, seed 42, weather noise during training. 165,144 parameters. Compared with
same-hour-yesterday, same-hour-last-week and Ridge (decisions 0002, 0003).

## Evaluation
Holdout September 2024, 323 feeder-days (daily 23:00 IST origins), same rows for every model. WAPE: GRU 3.66%, Ridge 4.33%, naive-168 6.99%, naive-24 11.16%.
MAE 2.40 kW and RMSE 3.65 kW (GRU). With simulated weather-forecast error: GRU 3.68%, Ridge 4.56%. Per feeder GRU WAPE 2.6% (F06) to 5.1% (F02).
Holidays: 4.87% (GRU) vs 20.79% (Ridge), based on one holiday day. Daily peak: 3.83% error in peak kW; the peak hour is within one hour of the
true peak on 74.6% of feeder-days. Rolling origin Apr-Sep 2024: GRU beats Ridge in 6/6 months, mean relative gain 9.0% (range 1.2% to 20.5%).
Largest bias: F12 under-forecasts by 1.15 kW on average. Evidence: `docs/forecast/`.

## Limits and failure modes
- Trained and tested on synthetic data with simplified weather-demand relationships: results do not transfer to a real network.
- Seed-to-seed variance not measured; Ridge baseline not tuned (and odd on F06); no no-weather ablation.
- Holiday evidence is one day; the Oct-Dec 2024 holiday dates in the calendar are guesses.
- Weather noise is simulated, not taken from real forecasts. Accuracy depends on the quality of next-day weather.
- Needs 168 h of history without gaps longer than 3 h; otherwise the service returns 409 rather than a forecast.
- Peak timing is only moderately accurate. Do not use it to schedule to the hour without a margin.
- Adding a feeder requires retraining (embedding sized to 12). Not valid for load shapes unlike the training period (extreme events, outages).

## Operation
Versioned in MLflow (`forecast` model, `champion` and `challenger` aliases); every forecast row stores `model_version`. Loaded once at service startup.
Retraining triggers and gate rule: decision 0006 (proposed thresholds). Roll back by moving the `champion` alias to the previous version and
restarting the service; roll back immediately if rolling 7-day WAPE exceeds 5.5% for 3 days after a promotion or if `/ready` fails.
