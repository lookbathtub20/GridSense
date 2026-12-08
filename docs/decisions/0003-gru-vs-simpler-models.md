# Decision record

**Title:** Does the GRU earn its complexity over a linear model?
**Squad / author:** Forecasting
**Status:** accepted, with a stated caveat

## Context
The brief requires evidence that a deep model beats simpler alternatives. Baselines: same-hour-yesterday, same-hour-last-week,
and a regularised linear model (Ridge, alpha 10) on lags, future weather/calendar, feeder and weekday.

## Options considered
1. Ship the Ridge model (cheap, explainable).
2. Ship the GRU.

## Decision
Ship the GRU. Evidence (WAPE, daily 23:00 IST origins, lower is better):
- Fixed holdout, Sep 2024: GRU 3.66%, Ridge 4.33%, naive-168 6.99%, naive-24 11.16%.
- Rolling origin, six monthly cutoffs Apr-Sep 2024 (`docs/forecast/rolling_origin.csv`): GRU beats Ridge in 6 of 6 origins; relative
  gain 20.5, 1.2, 3.3, 2.0, 13.0, 13.9 percent, mean 9.0%. The gain is small in May and July.
- Holidays: GRU 4.87% vs Ridge 20.79% vs naive-168 52.70% (one holiday day in the holdout, so thin evidence).
- Cost: 5.3 minutes to train on a T4, 18 ms per forecast on CPU, 0.66 MB.

## Consequences
Caveat: the Ridge baseline was not tuned (no holiday interactions, no extra lags), and it behaves oddly on F06 (7.6% vs 3.6% for naive-168),
so part of the gap may reflect a weak baseline. Seed-to-seed variance was not measured. If a stronger Ridge closes the gap to
under the 3% gate margin, revisit and consider shipping Ridge. Re-run the rolling-origin block of `training/colab_training_pipeline.py` after any change.
