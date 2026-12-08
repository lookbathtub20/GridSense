# Decision record

**Title:** Gap, outlier and outage rules used for forecast training and serving
**Squad / author:** Forecasting
**Status:** accepted

## Context
Raw feeder load has duplicates, MW/kW mixing, negatives, spikes above 3x rated capacity, 1-2 hour holes and one 120-hour gap on F10.

## Options considered
1. Interpolate everything; zero-fill gaps.
2. Interpolate up to 2 hours, mark `is_estimated`, leave longer gaps empty and exclude windows touching them.
3. Mask outage hours using `outage_events.csv`.

## Decision
Option 2, plus outage masking (option 3) in the training notebook. Values <= 0 or above 1.5x rated capacity become NaN; MW converted to kW;
duplicates keep the last row; weather temperature outside 5-48 degC is invalid and humidity is clipped to 0-100. Windows whose inputs or
targets contain NaN are dropped. A check of load during recorded outages (`checks.outage_behaviour`, 57 hours compared) found a median of
0.99x the same hour last week and no hour below 0.5x: outages do not appear as load dips in this data, so masking removes few hours and
the serving path does not need an outage-specific rule. Serving applies the same weather hygiene, interpolates history gaps up to 3 hours,
and returns HTTP 409 `insufficient_history` for longer gaps rather than inventing data.

## Consequences
If the real data shows outage dips, forecasts right after an outage will be biased low; revisit. The Platform pipeline owns the official
cleaning rules; any difference from these rules must be reconciled in its data quality report.
