# Decision record

**Title:** Which weather the model sees at training and at inference
**Squad / author:** Forecasting
**Status:** accepted

## Context
Only actual weather exists in the supplied data. In production, tomorrow's weather is itself a forecast with error, so evaluating on
actual weather overstates accuracy.

## Options considered
1. Train and test on actual weather (optimistic).
2. Remove weather features.
3. Train with simulated forecast error on the future weather, and report scores both with and without the same noise.

## Decision
Option 3. Training perturbs the known-future temperature and humidity with a persistent per-day bias plus hourly jitter
(about +-1.5 degC and +-6% humidity). Evaluation reports `*_nwx` columns with the same noise. Result on the Sep 2024 holdout: GRU
3.66% -> 3.68% with noisy weather; Ridge 4.33% -> 4.56%. History weather is actual; the service uses the `weather` table for the target
day and falls back to same-hour-yesterday if rows are missing (response flagged `degraded`).

## Consequences
The noise level is an assumption, not measured. Real weather forecasts have structured errors (timing, extremes) that this does not
capture. Replace the simulation with real forecast archives if they become available. A no-weather ablation has not been run.
