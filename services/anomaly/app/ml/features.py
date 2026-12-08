"""Domain features for GridSense meter anomaly detection."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import text

FEATURES = [
    "load_factor",
    "night_day_ratio",
    "zero_streak_max",
    "week_change",
    "peer_z",
    "feeder_corr",
    "temp_sensitivity",
    "energy_mean",
    "energy_std",
    "energy_cv",
    "zero_fraction",
    "sanctioned_utilization",
    "missing_fraction",
]


def _longest_true_run(mask) -> int:
    best = run = 0
    for v in mask:
        run = run + 1 if bool(v) else 0
        best = max(best, run)
    return int(best)


def _compute_robust_peer_z(df: pd.DataFrame) -> pd.Series:
    """Peer deviation within consumer category using median + MAD."""
    cat = df.groupby("category")["energy_mean"]
    med = cat.transform("median")
    mad = df.groupby("category")["energy_mean"].transform(
        lambda s: (s - s.median()).abs().median()
    )
    peer_z = (df["energy_mean"] - med) / (1.4826 * mad + 1e-5)
    return peer_z.clip(-10.0, 10.0).fillna(0.0)


def build_meter_features(
    readings: pd.DataFrame,
    meters: pd.DataFrame,
    feeder_load: pd.DataFrame | None = None,
    weather: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Pure pandas feature builder (unit-testable without DB) for hourly meter kWh readings."""
    r = readings.copy()
    required = {"meter_id", "reading_ts", "value"}
    if not required.issubset(r.columns):
        raise ValueError(f"readings must contain {sorted(required)}")

    m = meters.copy()
    m["meter_id"] = m["meter_id"].astype(str).str.strip().str.upper()
    r["meter_id"] = r["meter_id"].astype(str).str.strip().str.upper()
    r = r[r["meter_id"].isin(set(m["meter_id"]))].copy()
    r["ts"] = pd.to_datetime(r["reading_ts"], utc=True, errors="coerce")
    r["value"] = pd.to_numeric(r["value"], errors="coerce")
    r = r.dropna(subset=["meter_id", "ts", "value"])
    if not r.empty:
        r = r[(r["value"] >= 0) & (r["value"] < r["value"].quantile(0.9999) * 5 + 1e-9)]
        r["local_hour"] = r["ts"].dt.tz_convert("Asia/Kolkata").dt.hour
        r = r.sort_values(["meter_id", "ts"]).drop_duplicates(["meter_id", "ts"], keep="last")

    rows = []
    for mid, g in r.groupby("meter_id", sort=False):
        x = g["value"].to_numpy(dtype=float)
        mean = float(np.mean(x)) if len(x) else 0.0
        peak = float(np.quantile(x, 0.95)) if len(x) else 0.0
        night = g.loc[g["local_hour"].between(0, 5), "value"].mean()
        day = g.loc[g["local_hour"].between(10, 17), "value"].mean()
        hourly = g.set_index("ts")["value"].resample("1h").mean()
        zero = hourly.fillna(0).to_numpy() <= 0.005

        end = hourly.index.max()
        recent = hourly.loc[hourly.index > end - pd.Timedelta(days=7)]
        prior = hourly.loc[
            (hourly.index <= end - pd.Timedelta(days=7))
            & (hourly.index > end - pd.Timedelta(days=35))
        ]
        week_change = (
            (float(recent.mean()) / max(float(prior.mean()), 1e-5) - 1.0)
            if len(recent) and len(prior) and pd.notna(recent.mean()) and pd.notna(prior.mean())
            else 0.0
        )
        rows.append(
            {
                "meter_id": str(mid),
                "load_factor": mean / peak if peak > 0 else 0.0,
                "night_day_ratio": (
                    float(night / max(float(day), 1e-5))
                    if pd.notna(night) and pd.notna(day)
                    else 0.0
                ),
                "zero_streak_max": _longest_true_run(zero),
                "week_change": float(np.clip(week_change, -5.0, 5.0)),
                "energy_mean": mean,
                "energy_std": float(np.std(x)) if len(x) else 0.0,
                "energy_cv": float(np.std(x) / max(mean, 1e-5)) if len(x) else 0.0,
                "zero_fraction": float(np.mean(x <= 0.005)) if len(x) else 0.0,
                "missing_fraction": float(hourly.isna().mean()) if len(hourly) else 1.0,
            }
        )

    f = pd.DataFrame(rows)
    if f.empty:
        return f

    f = m[["meter_id", "feeder_id", "category", "sanctioned_kw"]].merge(f, on="meter_id", how="inner")
    f["sanctioned_utilization"] = f["energy_mean"] / f["sanctioned_kw"].clip(lower=0.01)
    f["peer_z"] = _compute_robust_peer_z(f)
    f["feeder_corr"] = 0.0
    f["temp_sensitivity"] = 0.0

    if feeder_load is not None and len(feeder_load):
        fl = feeder_load.copy()
        fl["ts"] = pd.to_datetime(fl["timestamp"], utc=True, errors="coerce")
        fl["load_kw"] = pd.to_numeric(fl["load_kw"], errors="coerce")
        for mid, g in r.groupby("meter_id", sort=False):
            feeder = m.loc[m["meter_id"] == str(mid), "feeder_id"]
            if feeder.empty:
                continue
            fg = fl[fl["feeder_id"] == feeder.iloc[0]][["ts", "load_kw"]]
            joined = g[["ts", "value"]].merge(fg, on="ts", how="inner")
            if len(joined) >= 48 and joined["value"].std() > 0 and joined["load_kw"].std() > 0:
                f.loc[f["meter_id"] == str(mid), "feeder_corr"] = float(
                    joined["value"].corr(joined["load_kw"])
                )

    f[FEATURES] = f[FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return f


def extract_meter_features_from_db(
    conn,
    cutoff_ts: str = "2024-10-01T00:00:00Z",
) -> pd.DataFrame:
    """Extract all 13 behavioral features for every meter from PostgreSQL Silver/Gold tables."""
    base_sql = text(
        """
        WITH max_ts_cte AS (
            SELECT COALESCE(MAX(ts_start), CAST(:cutoff_ts AS TIMESTAMPTZ)) AS global_end
            FROM public.meter_readings
            WHERE ts_start < CAST(:cutoff_ts AS TIMESTAMPTZ)
        ),
        meter_agg AS (
            SELECT
                m.meter_id,
                m.feeder_id,
                m.category,
                m.sanctioned_kw,
                COUNT(r.kwh) AS reading_hours,
                AVG(r.kwh) AS energy_mean,
                COALESCE(STDDEV_POP(r.kwh), 0.0) AS energy_std,
                PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY r.kwh) AS peak_p95,
                AVG(CASE WHEN EXTRACT(HOUR FROM r.ts_start AT TIME ZONE 'Asia/Kolkata') BETWEEN 0 AND 5 THEN r.kwh END) AS night_kwh,
                AVG(CASE WHEN EXTRACT(HOUR FROM r.ts_start AT TIME ZONE 'Asia/Kolkata') BETWEEN 10 AND 17 THEN r.kwh END) AS day_kwh,
                AVG(CASE WHEN r.kwh <= 0.005 THEN 1.0 ELSE 0.0 END) AS zero_fraction,
                MIN(r.ts_start) AS min_ts,
                MAX(r.ts_start) AS max_ts,
                AVG(CASE WHEN r.ts_start > (SELECT global_end FROM max_ts_cte) - INTERVAL '7 days' THEN r.kwh END) AS recent_7d_mean,
                AVG(CASE WHEN r.ts_start <= (SELECT global_end FROM max_ts_cte) - INTERVAL '7 days'
                          AND r.ts_start > (SELECT global_end FROM max_ts_cte) - INTERVAL '35 days' THEN r.kwh END) AS prior_28d_mean,
                COALESCE(CORR(r.kwh, cl.load_kw), 0.0) AS feeder_corr,
                COALESCE(CORR(r.kwh, w.temp_c), 0.0) AS temp_sensitivity
            FROM public.meters m
            JOIN public.feeders f ON f.feeder_id = m.feeder_id
            LEFT JOIN public.meter_readings r
                ON r.meter_id = m.meter_id
               AND r.ts_start < CAST(:cutoff_ts AS TIMESTAMPTZ)
               AND r.is_estimated = FALSE
            LEFT JOIN public.clean_load cl
                ON cl.feeder_id = m.feeder_id AND cl.ts_start = r.ts_start
            LEFT JOIN public.weather w
                ON w.zone = f.zone AND w.ts_start = r.ts_start
            GROUP BY m.meter_id, m.feeder_id, m.category, m.sanctioned_kw
        ),
        zero_islands AS (
            SELECT
                meter_id,
                ts_start - (ROW_NUMBER() OVER (PARTITION BY meter_id ORDER BY ts_start) * INTERVAL '1 hour') AS grp
            FROM public.meter_readings
            WHERE ts_start < CAST(:cutoff_ts AS TIMESTAMPTZ)
              AND is_estimated = FALSE
              AND kwh <= 0.005
        ),
        zero_streaks AS (
            SELECT meter_id, MAX(streak_len) AS zero_streak_max
            FROM (
                SELECT meter_id, COUNT(*) AS streak_len
                FROM zero_islands
                GROUP BY meter_id, grp
            ) s
            GROUP BY meter_id
        )
        SELECT
            a.*,
            COALESCE(zs.zero_streak_max, 0) AS zero_streak_max
        FROM meter_agg a
        LEFT JOIN zero_streaks zs ON zs.meter_id = a.meter_id
        ORDER BY a.meter_id
        """
    )

    df = pd.read_sql(base_sql, conn, params={"cutoff_ts": cutoff_ts})
    if df.empty:
        return df

    df["energy_mean"] = pd.to_numeric(df["energy_mean"], errors="coerce").fillna(0.0)
    df["energy_std"] = pd.to_numeric(df["energy_std"], errors="coerce").fillna(0.0)
    df["peak_p95"] = pd.to_numeric(df["peak_p95"], errors="coerce").fillna(0.0)
    df["sanctioned_kw"] = pd.to_numeric(df["sanctioned_kw"], errors="coerce").fillna(1.0).clip(lower=0.01)

    df["load_factor"] = np.where(df["peak_p95"] > 0, df["energy_mean"] / df["peak_p95"], 0.0)
    df["night_day_ratio"] = np.where(
        df["night_kwh"].notna() & df["day_kwh"].notna(),
        df["night_kwh"].fillna(0.0) / np.maximum(df["day_kwh"].fillna(0.0), 1e-5),
        0.0,
    )
    df["energy_cv"] = df["energy_std"] / np.maximum(df["energy_mean"], 1e-5)
    df["sanctioned_utilization"] = df["energy_mean"] / df["sanctioned_kw"]
    df["zero_fraction"] = pd.to_numeric(df["zero_fraction"], errors="coerce").fillna(0.0)
    df["zero_streak_max"] = pd.to_numeric(df["zero_streak_max"], errors="coerce").fillna(0).astype(int)

    # Week-over-week change (latest 7d vs preceding 28d)
    recent = pd.to_numeric(df["recent_7d_mean"], errors="coerce")
    prior = pd.to_numeric(df["prior_28d_mean"], errors="coerce")
    has_wk = recent.notna() & prior.notna()
    df["week_change"] = np.where(
        has_wk,
        np.clip((recent / np.maximum(prior, 1e-5)) - 1.0, -5.0, 5.0),
        0.0,
    )

    # Missing fraction over meter active span
    span_hours = (
        pd.to_datetime(df["max_ts"], utc=True) - pd.to_datetime(df["min_ts"], utc=True)
    ).dt.total_seconds() / 3600.0 + 1.0
    reading_hours = pd.to_numeric(df["reading_hours"], errors="coerce").fillna(0.0)
    df["missing_fraction"] = np.where(
        span_hours > 0,
        np.clip(1.0 - (reading_hours / span_hours), 0.0, 1.0),
        1.0,
    )

    df["peer_z"] = _compute_robust_peer_z(df)
    df["feeder_corr"] = pd.to_numeric(df["feeder_corr"], errors="coerce").fillna(0.0)
    df["temp_sensitivity"] = pd.to_numeric(df["temp_sensitivity"], errors="coerce").fillna(0.0)

    df[FEATURES] = df[FEATURES].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return df
