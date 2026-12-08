# Decision record

**Title:** Time handling for forecasting (source conventions, storage, features)
**Squad / author:** Forecasting
**Status:** accepted

## Context
The three feeder-load source groups use different timestamp conventions (F01-F06 `+05:30`, F07-F09 `Z`, F10-F12 `dd/mm/yyyy HH:MM`) and
the weather file has naive timestamps. IST is UTC+5:30, so an hour that begins on an IST boundary begins at `:30` in UTC. A wrong
assumption shifts every forecast by an hour.

## Options considered
1. Round everything to UTC hour boundaries (what a literal reading of "normalise to UTC hour start" suggests).
2. Keep the true instant (`TIMESTAMPTZ`), build every feature in Asia/Kolkata wall-clock time.
3. Store IST wall-clock as naive timestamps.

## Decision
Option 2. `ts_start` is the true instant at which the hour begins; hour-of-day, weekday and holiday features are computed in
Asia/Kolkata. Training: `+05:30` rows as-is, `Z` rows converted +5:30, `dd/mm/yyyy` rows assumed IST. Evidence for the assumptions: the mean
temperature in every zone peaks at 14:00 IST, and feeder load peaks fall between 14:00 and 19:00 IST for all 12 feeders
(`docs/forecast/report.json`, `checks.timezone`). This is evidence, not proof for F10-F12 and the weather file.

## Consequences
Rounding to UTC hour starts would move data by 30 minutes: do not do it. If the Platform pipeline stores a different convention
for `ts_start`, forecasts shift. Verify with `scripts/seed_dev_db.py` data vs the Platform's `clean_load` before integration.
Revisit if the trainers confirm a different timezone for the `dd/mm/yyyy` file.
