# GridSense Data Quality Report

## 1. Ingestion Summary

All raw files in `data/raw/` were validated, normalized to UTC (`ts_start` = hour start), unit-standardized (`kW`, `kWh`, `°C`), deduplicated (keeping latest), and loaded idempotently into PostgreSQL. Zero rows were silently dropped.

| Table                 | Clean Rows Loaded |
| --------------------- | ----------------: |
| `feeders`             |                12 |
| `meters`              |               600 |
| `crews`               |                24 |
| `inspection_labels`   |                84 |
| `outage_events`       |                59 |
| `complaints`          |             1,602 |
| `weather`             |            60,091 |
| `clean_load`          |           181,952 |
| `meter_readings`      |         3,858,534 |
| **`quarantine_rows`** |         **6,447** |

## 2. Quarantine Breakdown

| Source File                         | Reason                                                                              | Rows Quarantined |
| ----------------------------------- | ----------------------------------------------------------------------------------- | ---------------: |
| `feeder_load_raw.csv.gz`            | `impossible_load_kw` (< 0 or > 2000 kW)                                             |              121 |
| `weather_raw.csv.gz`                | `impossible_weather_value` (temp outside [-20, 60]°C or humidity outside [0, 100]%) |               26 |
| `meter_readings_raw_2024-01.csv.gz` | `impossible_kwh` (< 0 or > 3× sanctioned_kw)                                        |              715 |
| `meter_readings_raw_2024-02.csv.gz` | `impossible_kwh`                                                                    |              628 |
| `meter_readings_raw_2024-03.csv.gz` | `impossible_kwh`                                                                    |              748 |
| `meter_readings_raw_2024-04.csv.gz` | `impossible_kwh`                                                                    |              695 |
| `meter_readings_raw_2024-05.csv.gz` | `impossible_kwh`                                                                    |              728 |
| `meter_readings_raw_2024-06.csv.gz` | `impossible_kwh`                                                                    |              696 |
| `meter_readings_raw_2024-07.csv.gz` | `impossible_kwh`                                                                    |              699 |
| `meter_readings_raw_2024-08.csv.gz` | `impossible_kwh`                                                                    |              713 |
| `meter_readings_raw_2024-09.csv.gz` | `impossible_kwh`                                                                    |              678 |

## 3. Known Limitations (per `data/DATA_CARD.md`)

- Synthetic dataset; weather-demand relationships and complaint styles are simplified.
- `inspections.csv` (84 rows) is a partial, non-random sample—not complete ground truth.
- October–December 2024 is held back for blind evaluation.
  has context menu
