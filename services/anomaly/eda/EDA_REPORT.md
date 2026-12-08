# GridSense Anomaly Intelligence — Exploratory Data Analysis Report

**Squad:** Anomaly Intelligence (Classical ML & Imbalanced Ranking)
**Branch:** `feat/anomaly-ml`
**Data Period Analyzed:** `2023-12-31 18:00 UTC` to `2024-09-30 18:00 UTC` (`2024-01-01` to `2024-09-30` IST)
**Held-Back Period:** October–December 2024 & ground-truth abnormal meter list (per [DATA_CARD.md](../../../data/DATA_CARD.md))

---

## 1. Executive Summary

We audited all raw telemetry, master metadata, feeder loads, weather, outages, holidays, complaints, and field inspection labels (`3,889,146` raw hourly meter rows across `600` meters and `12` feeders). Key takeaways that directly govern Phase 2 (Feature Pipeline) and Phase 3 (Modeling & Blending):

1. **Two upstream Platform ingestion bugs must be accounted for:**
   - **Slash-date (`DD/MM/YYYY`) bug:** `cleaning.py` parses mixed timestamps with `dayfirst=False`, shifting **`1,912`** feeder-load rows and **`10,679`** September meter-reading rows into **Oct–Dec 2024** (up to `2024-12-09`). Parsing non-ISO strings with `dayfirst=True` restores the exact Jan–Sep 2024 span.
   - **Estimated-flag mismatch (`'E'` vs `'estimated'`):** Raw meter readings tag estimated values as **`"E"`** (`19,606` raw / `19,447` clean rows), whereas `ingest.py` checks `.eq("estimated")`, leaving `is_estimated` always `False` in Postgres.
2. **Sanctioned-capacity normalization is non-negotiable:** Within categories, `sanctioned_kw` varies `5×` (`1–5 kW` household, `3–10 kW` commercial, `15–50 kW` industrial). Comparing raw `mean_kwh` (`|raw_peer_z|`) achieves `PR-AUC = 0.152` and `P@10 = 0.10` (**worse than the `0.119` random base rate**). Simply normalizing by `sanctioned_kw` (`|norm_peer_mad_z|`) lifts `PR-AUC` to **`0.392`** (`P@10 = 0.30`), and adding near-zero rate lifts `PR-AUC` to **`0.519`** (`P@10 = 0.60`, `Lift@10 = 5.04×`).
3. **All 10 `confirmed` inspections fall into 5 distinct domain archetypes** that cannot be caught by a single static 9-month mean:
   - *Dead / zeroed meters* (`M000346`, `M000543`)
   - *Partial-day / night zeroing* (`M000037`, `M000105`)
   - *Step-down / gradual bypass without zeros* (`M000299`, `M000306`, `M000391`, `M000181`)
   - *Frozen / flatlined meter* (`M000227`: `hourly_cv = 0.002`, `load_factor = 0.994`, `feeder_corr = -0.023`)
   - *Abnormal over-utilization / miscalibration* (`M000041`: `norm_peer_z = +2.643` before dropping in Q3)
4. **False positives (`n=14`) reveal 3 concrete traps:** unnormalized high-`sanctioned_kw` meters (`M000029`, `M000035`, `M000137`), temporary vacancy followed by recovery (`M000076`, `M000284`, `M000130`), and offline/silent meters (`M000409` stopped reporting on `2024-04-06` and has `0` observations in its pre-inspection window).
5. **Strong label & selection bias:** `inspections.csv` covers `84 / 600` meters with **`0` confirmed cases in `industrial`** (`6` inspected) and `0` in `F09` despite `F09` having the **highest feeder energy balance gap (`13.43%`)**. Per-category unsupervised detection is therefore essential alongside any supervised classifier.

---

## 2. Data Quality, Cleaning & Gap Audit

| Source                               |  Raw Rows | Clean Unique Rows |                  Quarantined | Duplicates Removed | Notes                                                                                   |
| ------------------------------------ | --------: | ----------------: | ---------------------------: | -----------------: | --------------------------------------------------------------------------------------- |
| `meter_readings_raw_2024-*.csv.gz` | 3,889,146 |         3,858,530 |   6,300 (`impossible_kwh`) |             24,306 | Mixed `kWh` (3,693,822) & `Wh` (195,324); `19,447` clean rows marked `'E'`      |
| `feeder_load_raw.csv.gz`           |   182,619 |           181,952 | 121 (`impossible_load_kw`) |                546 | `45,571` `DD/MM/YYYY HH:MM` rows; `1,912` shift past Sep 30 if `dayfirst=False` |
| `weather_raw.csv.gz`               |    60,297 |            60,091 |  26 (`impossible_weather`) |                 — | Mixed `°C` and `°F`; `2023-01-01` to `2024-09-30`                             |

- **Gap Structure (`6,577`-hour span):** Median observed hours per meter is `6,460` (`117` missing hours, `~1.8%`). Nearly all missingness consists of short 1–2h gaps (median `111` gap-hours in 1–2h runs; median `0` gap-hours in `>2h` runs), except structural/offline meters (`max_gap_hours = 71`, and `M000409` terminating early at `2,269` hours).
- **Silent/Offline vs. Zero-Consumption Edge Case:** Four uninspected meters (`M000359`, `M000414`, `M000224`, `M000186`) had `obs_hours = 0` in September 2024, whereas `M000019` and `M000026` actively reported `704` and `701` `0.000 kWh` readings. Feature pipelines must flag `obs_hours == 0` as **stale/offline telemetry** rather than `norm_load = 0.0` anomaly.

![Data Quality and Gaps](figures/01_data_quality_and_gaps.png)

---

## 3. Consumer Taxonomy & Sanctioned Capacity Normalization

| Category       | Meters | Sanctioned kW (min / median / max) | Sept Median `norm_load` | Diurnal Peak (IST)                                 |
| -------------- | -----: | ---------------------------------: | ------------------------: | -------------------------------------------------- |
| `household`  |    386 |                    1.0 / 2.0 / 5.0 |               ~0.16–0.18 | Morning (`06–08h`) & Evening (`18–20h`)      |
| `commercial` |    150 |                   3.0 / 5.0 / 10.0 |               ~0.17–0.19 | Daytime business hours (`08–17h`)               |
| `industrial` |     64 |                 15.0 / 15.0 / 50.0 |                     ~0.31 | Sustained shift (`06–17h`) with higher baseload |

Because `household` and `commercial` diurnal curves are near-inverses at night (`00–05h` vs `10–17h`), **`night_day_ratio` and peer Z-scores must always be computed strictly within each consumer category** after dividing consumption by `sanctioned_kw`.

![Category Load Profiles](figures/02_category_load_profiles.png)

---

## 4. Feeder Energy Balance & Exogenous Context

### Feeder Energy Balance Gap: $(E_{\text{in}} - \sum E_{\text{meters}}) / E_{\text{in}}$

To verify that feeder losses are not artifacts of missing meter telemetry, we compare the **raw gap** against the **completeness-adjusted gap** (restricted to hours where $\ge 90\%$ of meters on the feeder reported). Both agree within `0.03` percentage points:

- **Highest-loss feeders:** `F09` (**`13.43%`**, urban, `0` confirmed), `F01` (**`12.05%`**, semi-urban, `2` confirmed), `F06` (**`11.71%`**, rural, `1` confirmed), `F07` (**`11.64%`**, urban, `2` confirmed), `F04` (`10.90%`, `1` confirmed), `F08` (`10.51%`, `1` confirmed).
- **Lowest-loss feeders:** `F12` (`6.94%`, `0` confirmed), `F10` (`7.55%`, `0` confirmed).
- **Monthly trends:** `F09` rises to `18.3%` in July and stays `13.6–15.1%` in Aug–Sep; `F06` spikes to `18.1%` in Sep; `F04` and `F08` climb to `16.6–16.7%` in Aug–Sep—pointing directly to active late-Q3 losses.

![Feeder Energy Balance](figures/03_feeder_energy_balance.png)

### Outages, Weather & Holidays

- **Outage Overlap:** `2,821` of `27,263` near-zero meter-hours (`10.3%`) fall inside the `20` recorded 2024 feeder outage events (`89` feeder-hours). Masking recorded outage hours eliminates outage-induced zero-streak false positives.
- **Temperature Sensitivity:** Commercial and industrial normalized load rises sharply above `22°C`; household load rises monotonically from `12°C` to `32°C`.
- **Holiday Effect (`holidays.csv`):** On holidays, `commercial` load drops **`-59.4%`** (`0.1877 -> 0.0762`) and `industrial` drops **`-50.6%`** (`0.3159 -> 0.1561`), while `household` rises **`+11.3%`** (`0.1711 -> 0.1904`). Seven-day rolling change features (`week_change`) should either adjust for holidays or avoid treating holiday dips as commercial theft.
- **Complaints Cross-Check (`complaints.csv`):** `1,102` of `1,602` complaints reference a valid `meter_id`, with `22` linked to confirmed meters (useful for downstream Operations Agent context, kept separate from anomaly training to preserve service decoupling).

![Outage and Weather Context](figures/04_outage_and_weather_context.png)

---

## 5. Confirmed Archetypes & False-Positive Error Analysis (Leakage-Free)

Computing 30-day rolling features strictly **prior to `inspected_on`** (`[inspected_on - 30d, inspected_on)`) prevents future leakage and surfaces clear separation:

| Outcome (`n`)         | Median `norm_load` | Median `load_factor` | Median `night_day_ratio` | Median `norm_peer_z` | Median `win_change` |
| ----------------------- | -------------------: | ---------------------: | -------------------------: | ---------------------: | --------------------: |
| `confirmed` (10)      |     **0.1306** |       **0.3227** |           **0.1854** |      **-0.5432** |     **-0.0408** |
| `false_positive` (14) |               0.1896 |                 0.3762 |                     0.5728 |                +0.3288 |               -0.0137 |
| `no_issue` (60)       |               0.1821 |                 0.3704 |                     0.5922 |                -0.0491 |               -0.0085 |

- **Confirmed Archetypes (`n=10`):**
  1. *Dead / Zeroed (`M000346`, `M000543`):* `zero_pct = 1.000`, `zero_streak_max = 709–710h`.
  2. *Partial-day / Night Zeroing (`M000037`, `M000105`):* `zero_pct = 0.192–0.330`, `night_day_ratio = 0.177–0.190`, `hourly_cv ≈ 0.80`.
  3. *Step-down / Low Utilization (`M000299`, `M000306`, `M000391`, `M000181`):* `norm_peer_z` down to `-1.22`, `load_factor` down to `0.086` (`M000299`), or `win_change` `-11%` to `-23%`.
  4. *Frozen / Flatlined (`M000227`):* Constant `~0.64 kWh/h` (`hourly_cv = 0.002`, `load_factor = 0.994`, `feeder_corr = -0.023`).
  5. *Over-utilization (`M000041`):* `norm_peer_z = +2.643` prior to May inspection (followed by Q3 decline).
- **False-Positive Mitigation (`n=14`):**
  - *Temporary Vacancy & Recovery (`M000076`, `M000284`, `M000130`):* Drop near zero for 1–2 months and bounce back (`M000521` `+863%` recovery). Adding a recovery/recency indicator and longer-window context reduces flagging recovering homes.
  - *High Sanctioned Load (`M000029`, `M000035`, `M000137`):* Resolved by `sanctioned_kw` normalization.

![Confirmed Anomaly Archetypes](figures/05_confirmed_anomaly_archetypes.png)
![False Positives vs Confirmed](figures/06_false_positive_vs_confirmed.png)

---

## 6. Label Bias, Reference Baseline & Phase 2–3 Recommendations

### Reference Baseline Benchmark (`n=84`, Leakage-Free Point-in-Time)

| Baseline Rule                              |          PR-AUC |             P@10 |            R@10 |          Lift@10 |            P@15 |            P@25 |            P@35 |
| ------------------------------------------ | --------------: | ---------------: | --------------: | ---------------: | --------------: | --------------: | --------------: |
| Rule A: `                                  |      raw_peer_z | ` (unnormalized) |           0.152 |            0.100 |           0.100 |          0.84× |           0.200 |
| Rule B: `                                  | norm_peer_mad_z |   ` (normalized) |           0.392 |            0.300 |           0.300 |          2.52× |           0.200 |
| Rule C: `-norm_peer_mad_z + 5·zero_pct` | **0.519** |  **0.600** | **0.600** | **5.04×** | **0.400** | **0.280** | **0.200** |

### Top Active Uninspected Watchlist (Sept 2024, Excluding `obs_hours == 0` Offline Meters)

- **Dead / Zeroed:** `M000026` (`F01`, `zero_pct=1.000`, `701h` streak), `M000019` (`F01`, `zero_pct=1.000`, `704h` streak)
- **Intermittent / Partial Bypass:** `M000547` (`F11`, `zero_pct=0.632`), `M000532` (`F11`, `zero_pct=0.326`, `night_day_ratio=0.193`), `M000407` (`F09`, `zero_pct=0.334`, `night_day_ratio=0.156`)
- **Sustained Low Utilization:** `M000094` (`F02`, `norm_load=0.037`), `M000317` (`F07`, `norm_load=0.047`), `M000511` (`F11`, `norm_load=0.067`), `M000104` (`F03`, industrial, `norm_peer_mad_z=-1.825`), `M000600` (`F12`, industrial, `norm_peer_mad_z=-1.792`)

![Uninspected Watchlist and Bias](figures/07_uninspected_watchlist_and_bias.png)

### Limitations (per `data/DATA_CARD.md`)

- Dataset is synthetic; weather/calendar/demand dynamics are simplified and do not prove real-network performance.
- `inspections.csv` (`84` meters, `10` confirmed) is a small, non-random sample with `0` confirmed industrial labels—selection bias means supervised metrics on `n=84` overestimate performance on uninspected strata unless paired with per-category unsupervised scoring and random audit sampling.
- October–December 2024 is unseen; all Phase 2–3 splits must use strict **temporal + meter-grouped** validation.
