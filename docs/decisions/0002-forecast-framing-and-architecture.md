# Decision record

**Title:** Forecast framing and model architecture
**Squad / author:** Forecasting
**Status:** accepted

## Context
Planners need tomorrow's hourly load per feeder. The model must serve 12 feeders (65-339 kW rated) from about 21 months of hourly data.

## Options considered
1. One model per feeder.
2. One global GRU/LSTM with a feeder embedding.
3. Recursive one-step model fed back on itself.
4. Transformer.

## Decision
Global 2-layer GRU (hidden 96, dropout 0.2) with an 8-dimensional feeder embedding and a direct 24-output MLP head
(165,144 parameters, 0.66 MB). Forecast issued at 23:00 IST on D-1 for IST day D. Input: last L=168 hours of load, weather, calendar and an
`is_estimated` flag (9 features); the head also sees the next 24 hours of known weather and calendar (7 features). Loads are scaled per
feeder (mean/std of the training period), weather globally, all fitted on training data only.
A GRU rather than an LSTM: fewer parameters, faster, same behaviour here. Direct output avoids the error accumulation of recursion.
Per-feeder models would each see too little data; a Transformer is hard to justify at this data size.

## Consequences
One artifact serves every feeder, so adding a feeder needs retraining (the embedding is sized to 12). Known-future features make
the model sensitive to weather-forecast quality (see decision 0004). Revisit if feeders are added or the horizon changes.
