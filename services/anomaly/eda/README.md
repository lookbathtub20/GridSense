# Anomaly Intelligence — Exploratory Data Analysis (`eda/`)

Read-only EDA over `GridSense/data/raw/` supporting feature design, baseline benchmarking, decision records, and model card documentation for `services/anomaly/`.

## Contents
- `eda_runner.py` — Vectorized raw data loader, cleaning/timestamp audit, outage & holiday context checks, telemetry-adjusted feeder energy balance, leakage-free point-in-time feature generator, reference baseline benchmark, and figure builder.
- `anomaly_eda.ipynb` — Executed Jupyter notebook with narrative, diagnostic tables, and inline charts.
- `EDA_REPORT.md` — Executive technical data analysis and domain findings report.
- `EDA_NON_TECHNICAL_REPORT.md` — Plain-English summary written for non-technical readers and operations stakeholders.
- `figures/` — 7 high-DPI PNG charts referenced by `EDA_REPORT.md`.

## Reproduce
From the `GridSense/` root:
```bash
python services/anomaly/eda/eda_runner.py
jupyter nbconvert --to notebook --execute --inplace services/anomaly/eda/anomaly_eda.ipynb
```
