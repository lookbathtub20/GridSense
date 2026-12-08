# Forecast champion model: gru-d0f6d74b4d5f

- gru_forecaster.pt    weights (state_dict, 165,144 parameters, 0.66 MB)
- config.json          architecture sizes, per-feeder load scaler (mu, sd), temperature/humidity scalers, feeder order, version
- metrics.json         fixed-holdout WAPE for the Platform gate (holdout_wape = 3.658)
- golden_sample.npz    3 real input windows and the model's raw output (train/serve parity)
- golden_meta.json     the same 3 windows' expected kW forecasts

All files come from one training run (data through 2024-08-31, holdout 2024-09). Do not mix files from different runs.
Check: `cd services/forecast && python -m scripts.verify_artifacts ../../models/forecast/champion`
