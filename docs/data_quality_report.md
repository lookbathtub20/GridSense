# GridSense Data Quality Report

## 1. Ingestion & Medallion Summary

All raw datasets in `data/raw/` are landed into **Azurite Blob Storage** (`gridsense-bronze` container under `raw/<dataset>/<filename>`) with SHA-256 content hashing tracked in `bronze.blob_manifest`, then streamed into **PostgreSQL 16** Silver tables (`public.*`) and refreshed into Gold analytical tables/views (`gold.*`).

Every timestamp is normalized to UTC (`ts_start` floored to hour start, with tz-naive timestamps localized as `Asia/Kolkata`), physical units are standardized (`kW`, `kWh`, `°C`), duplicate keys are resolved (`keep="last"` + `ON CONFLICT DO UPDATE`), and every invalid or out-of-range row is quarantined into `public.quarantine_rows` with `source_file`, `row_number`, `reason`, and `raw_row`. **Zero rows are silently dropped.**

| Target Silver Table | Raw Rows Read | Intra-File Duplicates Removed | Rows Quarantined | Clean Rows Upserted |
|---|---:|---:|---:|---:|
| `public.feeders` | 12 | 0 | 0 | 12 |
| `public.meters` | 600 | 0 | 0 | 600 |
| `public.crews` | 24 | 0 | 0 | 24 |
| `public.inspection_labels` | 84 | 0 | 0 | 84 |
| `public.outage_events` | 59 | 0 | 0 | 59 |
| `public.complaints` | 1,602 | 0 | 0 | 1,602 |
| `public.weather` | 60,297 | 180 | 26 | 60,091 |
| `public.clean_load` | 182,619 | 546 | 121 | 181,952 |
| `public.meter_readings` (9 monthly files) | 3,889,146 | 24,257 | 6,300 | 3,858,589* |
| **`public.quarantine_rows`** | — | — | **6,447** | — |

*\*Note: Across the 9 monthly `meter_readings_raw_2024-*.csv.gz` files, intra-file cleaning yields `3,858,589` valid rows (`3,889,146 - 24,257 - 6,300`). When upserted across month boundaries via `ON CONFLICT (meter_id, ts_start) DO UPDATE`, 55 boundary-hour overlaps collapse to `~3,858,534` distinct `(meter_id, ts_start)` Silver rows.*

## 2. Monthly Meter Readings Breakdown

| Source File | Raw Rows | Duplicates (`keep="last"`) | Quarantined (`impossible_kwh`) | Clean Rows |
|---|---:|---:|---:|---:|
| `meter_readings_raw_2024-01.csv.gz` | 442,232 | 2,815 | 715 | 438,702 |
| `meter_readings_raw_2024-02.csv.gz` | 412,472 | 2,591 | 628 | 409,253 |
| `meter_readings_raw_2024-03.csv.gz` | 440,954 | 2,771 | 748 | 437,435 |
| `meter_readings_raw_2024-04.csv.gz` | 427,272 | 2,671 | 695 | 423,906 |
| `meter_readings_raw_2024-05.csv.gz` | 439,419 | 2,770 | 728 | 435,921 |
| `meter_readings_raw_2024-06.csv.gz` | 425,660 | 2,653 | 696 | 422,311 |
| `meter_readings_raw_2024-07.csv.gz` | 439,553 | 2,683 | 699 | 436,171 |
| `meter_readings_raw_2024-08.csv.gz` | 437,966 | 2,712 | 713 | 434,541 |
| `meter_readings_raw_2024-09.csv.gz` | 423,618 | 2,591 | 678 | 420,349 |
| **Total** | **3,889,146** | **24,257** | **6,300** | **3,858,589** |

## 3. Quarantine Breakdown by Source & Reason

| Source File | Reason | Rule / Threshold | Rows Quarantined |
|---|---|---|---:|
| `feeder_load_raw.csv.gz` | `impossible_load_kw` | `load_kw` NaN, `< 0`, or `> 2000` kW | 121 |
| `weather_raw.csv.gz` | `impossible_weather_value` | `temp_c` outside `[-20, 60]` °C or `humidity_pct` outside `[0, 100]`% | 26 |
| `meter_readings_raw_2024-01..09.csv.gz` | `impossible_kwh` | `kwh` NaN, `< 0`, or `> 3 × sanctioned_kw` | 6,300 |
| **Total** | | | **6,447** |

Additional defensive quarantine rules enforced in `app.pipelines.cleaning`:
- `invalid_timestamp`: Unparseable or missing timestamps after `ISO8601` + `mixed` parsing and `Asia/Kolkata` localization.
- `unknown_meter_id`: Readings referencing `meter_id` absent from `public.meters`.
- `unknown_feeder_id`: Feeder load rows referencing `feeder_id` absent from `public.feeders`.

## 4. Cleaning, Normalization & Idempotency Rules

1. **Bronze Landing & Dedup (`bronze.blob_manifest`)**: Each raw file is SHA-256 hashed and uploaded to Azurite `gridsense-bronze`. Identical re-uploads return `duplicate_skipped` without duplicating blobs or manifest rows.
2. **Timestamps**: Naive timestamps default to `Asia/Kolkata`, explicit offsets are respected, and all timestamps are converted to UTC (`ts_start` floored to hour for time-series tables; exact UTC for `outage_events` and `complaints`).
3. **Unit Standardization**:
   - Temperature: `F` / `°F` / `Fahrenheit` → `°C`; `K` → `°C`.
   - Power: `MW` (`× 1000`), `W` (`÷ 1000`) → `kW`.
   - Energy: `MWh` (`× 1000`), `Wh` (`÷ 1000`) → `kWh`.
4. **Idempotent Quarantine & Upserts**: Prior quarantine entries for a re-processed `source_file` are replaced before insertion; Silver tables use `ON CONFLICT DO UPDATE` (via chunked `COPY` into `TEMP TABLE tmp_meter_readings` for the 3.86M meter rows).
5. **Gold Refresh**: `gold.refresh_meter_features()` materializes `mean_kwh`, `max_kwh`, `load_factor`, `night_day_ratio`, `zero_pct`, and `peer_z` per meter; `gold.feeder_hourly_features` and `gold.executive_kpis` provide live analytical views.

## 5. Known Limitations (per `data/DATA_CARD.md`)

- Synthetic dataset; weather-demand relationships and complaint styles are simplified.
- `inspections.csv` (84 rows) is a partial, non-random sample—not complete ground truth.
- October–December 2024 data is held back for blind evaluation.
