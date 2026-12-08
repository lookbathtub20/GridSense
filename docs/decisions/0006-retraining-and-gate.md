# Decision record

**Title:** Retraining trigger and promotion gate inputs for the forecast model
**Squad / author:** Forecasting (with Platform)
**Status:** proposed: thresholds must be calibrated with the Platform squad

## Context
The brief requires a written retraining rule and a gate based on a fixed holdout.

## Options considered
1. Scheduled retraining only.
2. Trigger on error or drift, promote only through the gate.

## Decision
Option 2. Proposed triggers: rolling 7-day WAPE above 5.5% (1.5x the 3.66% holdout) for 3 consecutive days, or PSI above 0.25 on temperature or
load input distributions. Gate: challenger holdout WAPE <= 0.97 x champion on the fixed holdout (daily 23:00 IST origins, Sep 2024), no missing or
negative outputs, shape (24,), CPU latency within 100 ms (current model 18 ms), run id, data version and git SHA recorded in MLflow.
`models/forecast/champion/metrics.json` carries `holdout_wape` for the gate. New models register as `challenger`; the gate moves `champion`.

## Consequences
The holdout becomes stale as time passes; version it and extend it deliberately. Thresholds are untested guesses: calibrate PSI and WAPE
triggers on the real error history. Rollback is a one-step alias move; every forecast row stores `model_version`.
