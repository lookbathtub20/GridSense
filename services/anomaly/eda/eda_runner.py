"""Read-only Exploratory Data Analysis runner for GridSense Anomaly Intelligence.

Loads raw utility exports from GridSense/data/raw/, reproduces and audits Platform's
cleaning rules (without modifying raw data), computes leakage-free point-in-time
domain features, evaluates a simple reference baseline, and generates 7 diagnostic
figures in services/anomaly/eda/figures/.
"""

from __future__ import annotations

import glob
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

EDA_DIR = Path(__file__).resolve().parent
FIGURES_DIR = EDA_DIR / "figures"
RAW_DIR = EDA_DIR.parents[2] / "data" / "raw"

sns.set_theme(style="whitegrid", context="notebook", palette="deep")
plt.rcParams.update({
    "figure.dpi": 150,
    "savefig.dpi": 150,
    "axes.titlesize": 11,
    "axes.labelsize": 10,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
})


def fast_parse_ts_to_utc(series: pd.Series, floor_hour: bool = True, dayfirst: bool = True) -> pd.Series:
    """Parse mixed ISO8601 (+05:30/Z) and local IST timestamps into UTC efficiently.

    Uses exact strptime format masks before falling back to dateutil so 3.9M rows
    parse in seconds while correctly treating DD/MM/YYYY strings as IST.
    """
    s = series.astype(str).str.strip()
    out = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns, UTC]")

    m_iso_tz = s.str.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$", na=False)
    m_iso_z = s.str.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", na=False)
    m_dmy_hm = s.str.match(r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}$", na=False)
    m_ymd_hms = s.str.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", na=False)
    m_ymd_hm = s.str.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", na=False)

    if m_iso_tz.any():
        out.loc[m_iso_tz] = pd.to_datetime(s.loc[m_iso_tz], format="%Y-%m-%dT%H:%M:%S%z", errors="coerce", utc=True)
    if m_iso_z.any():
        out.loc[m_iso_z] = pd.to_datetime(s.loc[m_iso_z], format="%Y-%m-%dT%H:%M:%SZ", errors="coerce", utc=True)
    if m_dmy_hm.any():
        fmt = "%d/%m/%Y %H:%M" if dayfirst else "%m/%d/%Y %H:%M"
        naive = pd.to_datetime(s.loc[m_dmy_hm], format=fmt, errors="coerce")
        valid = naive.notna()
        if valid.any():
            loc = naive.loc[valid].dt.tz_localize("Asia/Kolkata", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
            out.loc[loc.index] = loc
    if m_ymd_hms.any():
        naive = pd.to_datetime(s.loc[m_ymd_hms], format="%Y-%m-%d %H:%M:%S", errors="coerce")
        valid = naive.notna()
        if valid.any():
            loc = naive.loc[valid].dt.tz_localize("Asia/Kolkata", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
            out.loc[loc.index] = loc
    if m_ymd_hm.any():
        naive = pd.to_datetime(s.loc[m_ymd_hm], format="%Y-%m-%d %H:%M", errors="coerce")
        valid = naive.notna()
        if valid.any():
            loc = naive.loc[valid].dt.tz_localize("Asia/Kolkata", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
            out.loc[loc.index] = loc

    rem = out.isna() & s.ne("nan") & s.ne("") & s.ne("None")
    if rem.any():
        sub = s.loc[rem]
        has_tz = sub.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", regex=True, na=False)
        if has_tz.any():
            out.loc[sub.index[has_tz]] = pd.to_datetime(sub.loc[has_tz], errors="coerce", format="mixed", utc=True)
        if (~has_tz).any():
            naive = pd.to_datetime(sub.loc[~has_tz], errors="coerce", dayfirst=dayfirst, format="mixed")
            valid = naive.notna()
            if valid.any():
                loc = naive.loc[valid].dt.tz_localize("Asia/Kolkata", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
                out.loc[loc.index] = loc

    if floor_hour:
        out = out.dt.floor("h")
    return out


def normalize_unit_series(val: pd.Series, unit: pd.Series, scale_map: dict[str, float]) -> pd.Series:
    out = pd.to_numeric(val, errors="coerce").astype(float)
    u = unit.astype(str).str.strip().str.lower()
    for key, factor in scale_map.items():
        mask = u == key
        if mask.any():
            out.loc[mask] *= factor
    return out


def load_all_data(raw_dir: Path = RAW_DIR) -> dict[str, Any]:
    """Load, standardize, and audit all GridSense raw tables into memory."""
    feeders = pd.read_csv(raw_dir / "feeders.csv")
    meters = pd.read_csv(raw_dir / "meters.csv")
    inspections = pd.read_csv(raw_dir / "inspections.csv")
    inspections["inspected_on"] = pd.to_datetime(inspections["inspected_on"])
    holidays = pd.read_csv(raw_dir / "holidays.csv")
    holidays["date"] = pd.to_datetime(holidays["date"]).dt.date

    outages = pd.read_csv(raw_dir / "outage_events.csv")
    outages["start_ts"] = fast_parse_ts_to_utc(outages["start_ts"], floor_hour=False)
    outages["end_ts"] = fast_parse_ts_to_utc(outages["end_ts"], floor_hour=False)
    outages["planned"] = outages["planned"].astype(bool)

    complaints = pd.read_csv(raw_dir / "complaints.csv")
    complaints["received_ts"] = fast_parse_ts_to_utc(complaints["received_ts"], floor_hour=False)

    # Weather
    w_raw = pd.read_csv(raw_dir / "weather_raw.csv.gz")
    w_raw["ts_start"] = fast_parse_ts_to_utc(w_raw["timestamp"], floor_hour=True)
    temp = pd.to_numeric(w_raw["temp"], errors="coerce").astype(float)
    is_f = w_raw["unit"].astype(str).str.strip().str.upper().isin(["F", "FAHRENHEIT", "°F"])
    temp.loc[is_f] = (temp.loc[is_f] - 32.0) * 5.0 / 9.0
    w_raw["temp_c"] = temp
    w_raw["humidity_pct"] = pd.to_numeric(w_raw["humidity_pct"], errors="coerce")
    w_bad_ts = int(w_raw["ts_start"].isna().sum())
    w_bad_val = int((w_raw["ts_start"].notna() & ~(w_raw["temp_c"].between(-20, 60) & w_raw["humidity_pct"].between(0, 100))).sum())
    weather = (
        w_raw[w_raw["ts_start"].notna() & w_raw["temp_c"].between(-20, 60) & w_raw["humidity_pct"].between(0, 100)]
        .drop_duplicates(subset=["zone", "ts_start"], keep="last")[["zone", "ts_start", "temp_c", "humidity_pct"]]
        .reset_index(drop=True)
    )

    # Feeder load
    fl_raw = pd.read_csv(raw_dir / "feeder_load_raw.csv.gz")
    fl_raw["ts_start_dayfirst"] = fast_parse_ts_to_utc(fl_raw["timestamp"], floor_hour=True, dayfirst=True)
    fl_raw["ts_start_buggy"] = fast_parse_ts_to_utc(fl_raw["timestamp"], floor_hour=True, dayfirst=False)
    fl_raw["load_kw"] = normalize_unit_series(fl_raw["load_kw"], fl_raw["unit"], {"mw": 1000.0, "w": 0.001})
    fl_bad_ts = int(fl_raw["ts_start_dayfirst"].isna().sum())
    fl_bad_val = int((fl_raw["ts_start_dayfirst"].notna() & ~fl_raw["load_kw"].between(0, 2000)).sum())
    fl_valid = fl_raw[fl_raw["ts_start_dayfirst"].notna() & fl_raw["load_kw"].between(0, 2000)].copy()
    fl_dups = int(len(fl_valid) - len(fl_valid.drop_duplicates(subset=["feeder_id", "ts_start_dayfirst"], keep="last")))
    feeder_load = (
        fl_valid.drop_duplicates(subset=["feeder_id", "ts_start_dayfirst"], keep="last")
        .rename(columns={"ts_start_dayfirst": "ts_start"})[["feeder_id", "ts_start", "load_kw"]]
        .reset_index(drop=True)
    )
    fl_buggy_post_sep = int((fl_raw["ts_start_buggy"] > pd.Timestamp("2024-09-30 23:59:59+00:00")).sum())

    # Meter readings
    sanctioned_map = dict(zip(meters["meter_id"], meters["sanctioned_kw"]))
    valid_meters = set(meters["meter_id"])
    mr_chunks = []
    audit_rows = []
    unit_totals: dict[str, int] = {}
    quality_totals: dict[str, int] = {}
    mr_buggy_post_sep = 0

    for fpath in sorted(glob.glob(str(raw_dir / "meter_readings" / "meter_readings_raw_*.csv.gz"))):
        fname = Path(fpath).name
        df = pd.read_csv(fpath)
        for k, v in df["unit"].fillna("missing").astype(str).value_counts().items():
            unit_totals[k] = unit_totals.get(k, 0) + int(v)
        for k, v in df["quality"].fillna("missing").astype(str).value_counts().items():
            quality_totals[k] = quality_totals.get(k, 0) + int(v)

        df["meter_id"] = df["meter_id"].astype(str).str.strip().str.upper()
        df["ts_start"] = fast_parse_ts_to_utc(df["reading_ts"], floor_hour=True, dayfirst=True)
        # Check September slash-date bug magnitude without slowing down all months
        if "2024-09" in fname:
            ts_bug = fast_parse_ts_to_utc(df["reading_ts"], floor_hour=True, dayfirst=False)
            mr_buggy_post_sep += int((ts_bug > pd.Timestamp("2024-09-30 23:59:59+00:00")).sum())

        df["kwh"] = normalize_unit_series(df["value"], df["unit"], {"mwh": 1000.0, "wh": 0.001})
        bad_meter = ~df["meter_id"].isin(valid_meters)
        bad_ts = df["ts_start"].isna()
        max_allowed = df["meter_id"].map(sanctioned_map).fillna(50.0) * 3.0
        bad_val = df["kwh"].isna() | (df["kwh"] < 0) | (df["kwh"] > max_allowed)

        clean = df[~bad_meter & ~bad_ts & ~bad_val][["meter_id", "ts_start", "kwh", "quality"]].copy()
        before_dedup = len(clean)
        clean = clean.drop_duplicates(subset=["meter_id", "ts_start"], keep="last")
        dups = before_dedup - len(clean)
        clean["is_estimated"] = clean["quality"].astype(str).str.strip().str.upper().isin(["E", "ESTIMATED"])
        mr_chunks.append(clean[["meter_id", "ts_start", "kwh", "is_estimated"]])

        audit_rows.append({
            "file": fname,
            "raw_rows": len(df),
            "unknown_meter": int(bad_meter.sum()),
            "invalid_ts": int((~bad_meter & bad_ts).sum()),
            "impossible_kwh": int((~bad_meter & ~bad_ts & bad_val).sum()),
            "duplicates_removed": int(dups),
            "clean_rows": len(clean),
            "estimated_rows": int(clean["is_estimated"].sum()),
        })

    meter_readings = (
        pd.concat(mr_chunks, ignore_index=True)
        .drop_duplicates(subset=["meter_id", "ts_start"], keep="last")
        .sort_values(["meter_id", "ts_start"])
        .reset_index(drop=True)
    )

    audit_df = pd.DataFrame(audit_rows)
    summary = {
        "weather_raw": len(w_raw),
        "weather_clean": len(weather),
        "weather_quarantined": w_bad_ts + w_bad_val,
        "feeder_load_raw": len(fl_raw),
        "feeder_load_clean": len(feeder_load),
        "feeder_load_quarantined": fl_bad_ts + fl_bad_val,
        "feeder_load_dups": fl_dups,
        "feeder_load_buggy_post_sep": fl_buggy_post_sep,
        "meter_readings_raw": int(audit_df["raw_rows"].sum()),
        "meter_readings_clean": len(meter_readings),
        "meter_readings_quarantined": int((audit_df["unknown_meter"] + audit_df["invalid_ts"] + audit_df["impossible_kwh"]).sum()),
        "meter_readings_dups": int(audit_df["duplicates_removed"].sum()),
        "meter_readings_estimated": int(meter_readings["is_estimated"].sum()),
        "meter_readings_09_buggy_post_sep": mr_buggy_post_sep,
        "unit_totals": unit_totals,
        "quality_totals": quality_totals,
    }

    return {
        "feeders": feeders,
        "meters": meters,
        "inspections": inspections,
        "holidays": holidays,
        "outages": outages,
        "complaints": complaints,
        "weather": weather,
        "feeder_load": feeder_load,
        "meter_readings": meter_readings,
        "audit_df": audit_df,
        "summary": summary,
    }


def analyze_gaps(meter_readings: pd.DataFrame) -> pd.DataFrame:
    """Compute per-meter missing hours and gap-run length buckets (1-2h vs >2h)."""
    min_ts = meter_readings["ts_start"].min()
    max_ts = meter_readings["ts_start"].max()
    total_span_hours = int((max_ts - min_ts).total_seconds() // 3600) + 1

    rows = []
    for mid, g in meter_readings.groupby("meter_id", sort=False):
        ts = g["ts_start"].sort_values()
        diffs = (ts.diff().dt.total_seconds().dropna() // 3600).astype(int)
        gaps = diffs[diffs > 1] - 1
        g_1_2 = int(gaps[(gaps >= 1) & (gaps <= 2)].sum())
        g_gt2 = int(gaps[gaps > 2].sum())
        rows.append({
            "meter_id": mid,
            "observed_hours": len(ts),
            "missing_hours": total_span_hours - len(ts),
            "gap_events_1_2h": int(((gaps >= 1) & (gaps <= 2)).sum()),
            "gap_hours_1_2h": g_1_2,
            "gap_events_gt2h": int((gaps > 2).sum()),
            "gap_hours_gt2h": g_gt2,
            "max_gap_hours": int(gaps.max()) if len(gaps) else 0,
        })
    return pd.DataFrame(rows)


def compute_feeder_energy_balance(data: dict[str, Any]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Compute raw and telemetry-completeness-adjusted feeder energy balance gaps."""
    mr = data["meter_readings"]
    meters = data["meters"]
    feeders = data["feeders"]
    fl = data["feeder_load"]
    insp = data["inspections"]

    mr_f = mr.merge(meters[["meter_id", "feeder_id"]], on="meter_id", how="left")
    hourly = mr_f.groupby(["feeder_id", "ts_start"], as_index=False).agg(
        sum_meter_kwh=("kwh", "sum"),
        reporting_meters=("meter_id", "nunique"),
    )
    hourly = fl[fl["ts_start"] >= mr["ts_start"].min()].merge(hourly, on=["feeder_id", "ts_start"], how="inner")
    hourly = hourly.merge(feeders[["feeder_id", "n_meters"]], on="feeder_id", how="left")
    hourly["completeness"] = hourly["reporting_meters"] / hourly["n_meters"]
    hourly["gap_raw"] = (hourly["load_kw"] - hourly["sum_meter_kwh"]) / hourly["load_kw"].replace(0, np.nan)
    hourly["month"] = hourly["ts_start"].dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m")

    # Completeness-adjusted: hours where >= 90% of meters on feeder reported (isolates non-dropout loss)
    full_cov = hourly[hourly["completeness"] >= 0.90]

    raw_agg = hourly.groupby("feeder_id", as_index=False).agg(
        hours_all=("load_kw", "count"),
        avg_reporting_pct=("completeness", "mean"),
        total_feeder_kwh=("load_kw", "sum"),
        total_meter_kwh=("sum_meter_kwh", "sum"),
    )
    raw_agg["eb_gap_raw"] = (raw_agg["total_feeder_kwh"] - raw_agg["total_meter_kwh"]) / raw_agg["total_feeder_kwh"]

    adj_agg = full_cov.groupby("feeder_id", as_index=False).agg(
        hours_ge90=("load_kw", "count"),
        adj_feeder_kwh=("load_kw", "sum"),
        adj_meter_kwh=("sum_meter_kwh", "sum"),
    )
    adj_agg["eb_gap_adj"] = (adj_agg["adj_feeder_kwh"] - adj_agg["adj_meter_kwh"]) / adj_agg["adj_feeder_kwh"]

    insp_m = insp.merge(meters[["meter_id", "feeder_id"]], on="meter_id", how="left")
    insp_agg = insp_m.groupby("feeder_id", as_index=False).agg(
        insp_total=("outcome", "count"),
        insp_confirmed=("outcome", lambda s: int((s == "confirmed").sum())),
        insp_fp=("outcome", lambda s: int((s == "false_positive").sum())),
    )

    summary = (
        feeders[["feeder_id", "zone", "zone_name", "area_type", "rated_kw", "n_meters"]]
        .merge(raw_agg, on="feeder_id", how="left")
        .merge(adj_agg, on="feeder_id", how="left")
        .merge(insp_agg, on="feeder_id", how="left")
        .fillna({"insp_total": 0, "insp_confirmed": 0, "insp_fp": 0})
    )
    summary[["insp_total", "insp_confirmed", "insp_fp"]] = summary[["insp_total", "insp_confirmed", "insp_fp"]].astype(int)

    monthly_eb = (
        full_cov[full_cov["month"] >= "2024-01"]
        .groupby(["feeder_id", "month"], as_index=False)
        .agg(f_kwh=("load_kw", "sum"), m_kwh=("sum_meter_kwh", "sum"))
    )
    monthly_eb["eb_gap_adj"] = (monthly_eb["f_kwh"] - monthly_eb["m_kwh"]) / monthly_eb["f_kwh"]
    return summary.sort_values("eb_gap_adj", ascending=False), monthly_eb


def _max_streak(bool_arr: np.ndarray) -> int:
    if not bool_arr.any():
        return 0
    padded = np.concatenate(([False], bool_arr, [False]))
    starts = np.where(padded[1:] & ~padded[:-1])[0]
    ends = np.where(~padded[1:] & padded[:-1])[0]
    return int((ends - starts).max())


def compute_meter_window_features(
    mr_clean: pd.DataFrame,
    meters: pd.DataFrame,
    feeders: pd.DataFrame,
    feeder_load: pd.DataFrame,
    weather: pd.DataFrame,
    ref_ts_map: dict[str, pd.Timestamp] | pd.Timestamp,
    window_days: int = 30,
) -> pd.DataFrame:
    """Compute leakage-free domain features per meter strictly BEFORE ref_ts.

    ref_ts_map can be a single UTC Timestamp (e.g., end of Sept 2024) or a dict
    mapping meter_id -> inspection cutoff timestamp (for point-in-time evaluation).
    """
    if isinstance(ref_ts_map, pd.Timestamp):
        cutoff_s = pd.Series(ref_ts_map, index=meters["meter_id"])
    else:
        cutoff_s = pd.Series(ref_ts_map)

    df = mr_clean[~mr_clean["is_estimated"]].merge(
        meters[["meter_id", "feeder_id", "category", "sanctioned_kw"]], on="meter_id", how="inner"
    )
    df["cutoff_ts"] = df["meter_id"].map(cutoff_s)
    df = df[df["cutoff_ts"].notna() & (df["ts_start"] < df["cutoff_ts"])].copy()

    # Window masks relative to each meter's cutoff_ts
    age_days = (df["cutoff_ts"] - df["ts_start"]).dt.total_seconds() / 86400.0
    df["in_win"] = age_days <= window_days
    df["in_7d"] = age_days <= 7.0
    df["in_prev28d"] = (age_days > 7.0) & (age_days <= 35.0)
    df["in_prior_win"] = (age_days > window_days) & (age_days <= 2 * window_days)

    ts_ist = df["ts_start"].dt.tz_convert("Asia/Kolkata")
    df["hour_ist"] = ts_ist.dt.hour
    df["is_weekend"] = ts_ist.dt.dayofweek >= 5

    # Attach feeder load and zone temp for correlation/sensitivity in window
    df = df.merge(feeders[["feeder_id", "zone"]], on="feeder_id", how="left")
    df = df.merge(feeder_load[["feeder_id", "ts_start", "load_kw"]], on=["feeder_id", "ts_start"], how="left")
    df = df.merge(weather[["zone", "ts_start", "temp_c"]], on=["zone", "ts_start"], how="left")

    win = df[df["in_win"]].sort_values(["meter_id", "ts_start"])
    rows = []
    for mid, g in win.groupby("meter_id", sort=False):
        kwh = g["kwh"].to_numpy()
        sanc = float(g["sanctioned_kw"].iloc[0])
        mean_k = float(np.mean(kwh))
        std_k = float(np.std(kwh))
        max_k = float(np.max(kwh))
        lf = mean_k / max_k if max_k > 0 else 0.0
        cv = std_k / mean_k if mean_k > 1e-6 else 0.0

        night_vals = g.loc[g["hour_ist"].between(0, 5), "kwh"]
        day_vals = g.loc[g["hour_ist"].between(10, 17), "kwh"]
        night_m = float(night_vals.mean()) if len(night_vals) else np.nan
        day_m = float(day_vals.mean()) if len(day_vals) else np.nan
        ndr = night_m / day_m if (pd.notna(day_m) and day_m > 1e-4) else 0.0

        wknd_m = float(g.loc[g["is_weekend"], "kwh"].mean()) if g["is_weekend"].any() else np.nan
        wkdy_m = float(g.loc[~g["is_weekend"], "kwh"].mean()) if (~g["is_weekend"]).any() else np.nan
        wknd_ratio = wknd_m / wkdy_m if (pd.notna(wkdy_m) and wkdy_m > 1e-4) else 1.0

        z_arr = kwh <= 0.01
        z_pct = float(np.mean(z_arr))
        z_streak = _max_streak(z_arr)
        flat_streak = _max_streak(np.abs(np.diff(kwh, prepend=kwh[0])) < 1e-5) if len(kwh) > 1 else 0

        sub_fc = g[["kwh", "load_kw"]].dropna()
        f_corr = (
            float(sub_fc["kwh"].corr(sub_fc["load_kw"]))
            if len(sub_fc) > 24 and sub_fc["kwh"].std() > 1e-6 and sub_fc["load_kw"].std() > 1e-6
            else 0.0
        )

        sub_ts = g[["kwh", "temp_c"]].dropna()
        if len(sub_ts) > 24 and sub_ts["temp_c"].var() > 1e-6:
            t_slope = float(np.cov(sub_ts["temp_c"], sub_ts["kwh"], ddof=1)[0, 1] / sub_ts["temp_c"].var(ddof=1))
        else:
            t_slope = 0.0

        rows.append({
            "meter_id": mid,
            "feeder_id": g["feeder_id"].iloc[0],
            "category": g["category"].iloc[0],
            "sanctioned_kw": sanc,
            "obs_hours": len(g),
            "mean_kwh": mean_k,
            "norm_load": mean_k / sanc if sanc > 0 else 0.0,
            "load_factor": lf,
            "hourly_cv": cv,
            "night_day_ratio": ndr,
            "weekend_weekday_ratio": wknd_ratio,
            "zero_pct": z_pct,
            "zero_streak_max": z_streak,
            "flatline_streak_max": flat_streak,
            "feeder_corr": f_corr,
            "temp_sensitivity": t_slope,
        })

    res = pd.DataFrame(rows)
    # Preserve all meters in cutoff_s even if they had 0 observations in the window (e.g., M000409 long gap)
    target_meters = meters[meters["meter_id"].isin(cutoff_s.dropna().index)][
        ["meter_id", "feeder_id", "category", "sanctioned_kw"]
    ].copy()
    if res.empty:
        res = target_meters
    else:
        res = target_meters.merge(res.drop(columns=["feeder_id", "category", "sanctioned_kw"]), on="meter_id", how="left")
    num_defaults = {
        "obs_hours": 0,
        "mean_kwh": 0.0,
        "norm_load": 0.0,
        "load_factor": 0.0,
        "hourly_cv": 0.0,
        "night_day_ratio": 0.0,
        "weekend_weekday_ratio": 1.0,
        "zero_pct": 0.0,
        "zero_streak_max": 0,
        "flatline_streak_max": 0,
        "feeder_corr": 0.0,
        "temp_sensitivity": 0.0,
    }
    for c, dval in num_defaults.items():
        if c not in res.columns:
            res[c] = dval
        else:
            res[c] = res[c].fillna(dval)
    res["obs_hours"] = res["obs_hours"].astype(int)

    # 7d vs prior 28d step change & 30d vs prior 30d step change & recovery ratio
    m7 = df[df["in_7d"]].groupby("meter_id")["kwh"].mean()
    m28 = df[df["in_prev28d"]].groupby("meter_id")["kwh"].mean()
    m_prior = df[df["in_prior_win"]].groupby("meter_id")["kwh"].mean()

    res["mean_7d"] = res["meter_id"].map(m7).fillna(res["mean_kwh"])
    res["mean_prev28d"] = res["meter_id"].map(m28)
    res["week_change"] = ((res["mean_7d"] / res["mean_prev28d"].replace(0, np.nan)) - 1.0).fillna(0.0)
    res["win_change"] = ((res["mean_kwh"] / res["meter_id"].map(m_prior).replace(0, np.nan)) - 1.0).fillna(0.0)

    # Category peer Z-scores (both raw mean_kwh for comparison and sanctioned-normalized norm_load)
    cat_raw = res.groupby("category")["mean_kwh"].agg(["mean", "std"]).rename(columns={"mean": "raw_mu", "std": "raw_sd"})
    cat_norm = res.groupby("category")["norm_load"].agg(["mean", "std", "median"]).rename(
        columns={"mean": "norm_mu", "std": "norm_sd", "median": "norm_med"}
    )
    res = res.merge(cat_raw, on="category", how="left").merge(cat_norm, on="category", how="left")
    res["raw_peer_z"] = (res["mean_kwh"] - res["raw_mu"]) / res["raw_sd"].replace(0, 1.0)
    res["norm_peer_z"] = (res["norm_load"] - res["norm_mu"]) / res["norm_sd"].replace(0, 1.0)
    # Robust MAD Z-score on norm_load
    mad = res.groupby("category")["norm_load"].transform(lambda s: np.median(np.abs(s - np.median(s))))
    res["norm_peer_mad_z"] = (res["norm_load"] - res["norm_med"]) / (1.4826 * mad.replace(0, 1e-6))

    return res


def analyze_outage_and_context(data: dict[str, Any]) -> dict[str, Any]:
    """Check outage overlap with meter zeros, weather sensitivity, holidays, and complaints."""
    mr = data["meter_readings"]
    meters = data["meters"]
    feeders = data["feeders"]
    outages = data["outages"]
    holidays = data["holidays"]
    complaints = data["complaints"]
    insp = data["inspections"]

    # Outage hours mapped to (feeder_id, ts_start)
    outage_2024 = outages[outages["end_ts"] >= mr["ts_start"].min()].copy()
    outage_hour_rows = []
    for _, r in outage_2024.iterrows():
        hrs = pd.date_range(r["start_ts"].floor("h"), r["end_ts"].floor("h"), freq="h", tz="UTC")
        for h in hrs:
            outage_hour_rows.append((r["feeder_id"], h, r["planned"]))
    out_df = pd.DataFrame(outage_hour_rows, columns=["feeder_id", "ts_start", "planned"]).drop_duplicates(["feeder_id", "ts_start"])

    mr_zeros = mr[(~mr["is_estimated"]) & (mr["kwh"] <= 0.01)].merge(meters[["meter_id", "feeder_id"]], on="meter_id")
    mr_zeros = mr_zeros.merge(out_df, on=["feeder_id", "ts_start"], how="left")
    zero_in_outage = int(mr_zeros["planned"].notna().sum())
    zero_total = len(mr_zeros)

    # Holiday vs non-holiday normalized load by category
    mr_ist = mr[~mr["is_estimated"]].merge(meters[["meter_id", "category", "sanctioned_kw"]], on="meter_id")
    mr_ist["date_ist"] = mr_ist["ts_start"].dt.tz_convert("Asia/Kolkata").dt.date
    mr_ist["is_holiday"] = mr_ist["date_ist"].isin(set(holidays["date"]))
    mr_ist["norm_kwh"] = mr_ist["kwh"] / mr_ist["sanctioned_kw"]
    hol_summary = mr_ist.groupby(["category", "is_holiday"])["norm_kwh"].mean().unstack()
    hol_summary["pct_diff"] = (hol_summary[True] / hol_summary[False] - 1.0) * 100.0

    # Complaints cross-check
    cmp_valid = complaints[complaints["consumer_ref"].notna()].copy()
    cmp_in_meters = cmp_valid["consumer_ref"].isin(set(meters["meter_id"])).sum()
    cmp_insp = cmp_valid.merge(insp, left_on="consumer_ref", right_on="meter_id", how="inner")

    return {
        "outage_events_2024": len(outage_2024),
        "outage_feeder_hours": len(out_df),
        "zero_hours_total": zero_total,
        "zero_hours_during_outage": zero_in_outage,
        "zero_hours_outside_outage": zero_total - zero_in_outage,
        "holiday_norm_load": hol_summary,
        "complaints_total": len(complaints),
        "complaints_with_meter_ref": int(cmp_in_meters),
        "complaints_on_inspected_meters": len(cmp_insp),
        "complaints_on_confirmed_meters": int((cmp_insp["outcome"] == "confirmed").sum()),
    }


def evaluate_reference_baseline(pit_df: pd.DataFrame, insp: pd.DataFrame, ks: tuple[int, ...] = (10, 15, 25, 35)) -> pd.DataFrame:
    """Evaluate a simple reference rule (|norm_peer_mad_z|) on inspected meters."""
    from sklearn.metrics import average_precision_score

    eval_df = pit_df.merge(insp[["meter_id", "outcome"]], on="meter_id", how="inner").copy()
    eval_df["y"] = (eval_df["outcome"] == "confirmed").astype(int)
    base_rate = float(eval_df["y"].mean())

    # Reference 1: abs(raw_peer_z); Reference 2: abs(norm_peer_mad_z); Reference 3: -norm_peer_mad_z (low consumption)
    rules = {
        "Rule A: |raw_peer_z| (unnormalized)": eval_df["raw_peer_z"].abs(),
        "Rule B: |norm_peer_mad_z| (normalized)": eval_df["norm_peer_mad_z"].abs(),
        "Rule C: -norm_peer_mad_z + zero_pct": (-eval_df["norm_peer_mad_z"]).clip(lower=0) + 5.0 * eval_df["zero_pct"],
    }
    rows = []
    for name, score in rules.items():
        tmp = eval_df.assign(score=score).sort_values("score", ascending=False).reset_index(drop=True)
        pr_auc = float(average_precision_score(tmp["y"], tmp["score"]))
        rec = {"rule": name, "n_eval": len(tmp), "n_pos": int(tmp["y"].sum()), "base_rate": round(base_rate, 3), "pr_auc": round(pr_auc, 3)}
        for k in ks:
            top = tmp.head(k)
            prec_k = float(top["y"].mean())
            rec_k = float(top["y"].sum() / tmp["y"].sum())
            lift_k = prec_k / base_rate if base_rate > 0 else 0.0
            rec[f"P@{k}"] = round(prec_k, 3)
            rec[f"R@{k}"] = round(rec_k, 3)
            rec[f"Lift@{k}"] = round(lift_k, 2)
        rows.append(rec)
    return pd.DataFrame(rows)


def generate_all_figures(data: dict[str, Any], gap_df: pd.DataFrame, eb_df: pd.DataFrame, eb_monthly: pd.DataFrame, pit_df: pd.DataFrame, sep_df: pd.DataFrame, ctx: dict[str, Any]) -> list[Path]:
    """Generate all 7 EDA figures and return their saved file paths."""
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    mr = data["meter_readings"]
    meters = data["meters"]
    feeders = data["feeders"]
    insp = data["inspections"]
    fl = data["feeder_load"]
    weather = data["weather"]
    audit = data["audit_df"]
    summ = data["summary"]

    # --- Figure 1: Data Quality & Gaps ---
    fig, axes = plt.subplots(2, 2, figsize=(13, 9))
    ax = axes[0, 0]
    q_bars = audit[["file", "impossible_kwh", "duplicates_removed"]].copy()
    q_bars["month"] = q_bars["file"].str.extract(r"(2024-\d{2})")
    q_bars.set_index("month")[["impossible_kwh", "duplicates_removed"]].plot(kind="bar", ax=ax, color=["#d95f02", "#7570b3"])
    ax.set_title("Meter Readings Quarantined & Deduplicated per Month")
    ax.set_ylabel("Row count")
    ax.tick_params(axis="x", rotation=45)

    ax = axes[0, 1]
    labels = ["Total Raw\n(3.89M)", "Clean Unique\n(3.86M)", "Wh Units\n(195k)", "Duplicates\n(24.3k)", "Est. Flag 'E'\n(19.4k)", "Impossible kWh\n(6.3k)"]
    vals = [summ["meter_readings_raw"], summ["meter_readings_clean"], summ["unit_totals"].get("Wh", 0), summ["meter_readings_dups"], summ["meter_readings_estimated"], summ["meter_readings_quarantined"]]
    bars = ax.bar(labels, vals, color=["#4c72b0", "#55a868", "#8172b3", "#ccb974", "#64b5cd", "#c44e52"])
    ax.set_yscale("log")
    ax.set_title("Data Volume & Quality Flags (Log Scale)")
    ax.set_ylabel("Rows (log scale)")
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v * 1.15, f"{v:,}", ha="center", va="bottom", fontsize=7.5)
    ax.tick_params(axis="x", rotation=20)

    ax = axes[1, 0]
    bug_labels = ["Feeder Load\n(dayfirst=False)", "Meter Readings 09\n(dayfirst=False)", "With dayfirst=True\n(Both Sources)"]
    bug_vals = [summ["feeder_load_buggy_post_sep"], summ["meter_readings_09_buggy_post_sep"], 0]
    bars = ax.bar(bug_labels, bug_vals, color=["#c44e52", "#dd8452", "#55a868"])
    ax.set_ylim(0, max(bug_vals) * 1.18)
    ax.set_title("Rows Misparsed Beyond 2024-09-30 (DD/MM/YYYY Bug)")
    ax.set_ylabel("Rows shifted into Oct–Dec 2024")
    for b, v in zip(bars, bug_vals):
        ax.text(b.get_x() + b.get_width() / 2, v + max(bug_vals) * 0.02, f"{v:,}", ha="center", va="bottom", fontsize=8.5)

    ax = axes[1, 1]
    ax.hist(gap_df["missing_hours"], bins=30, color="#4c72b0", alpha=0.85, edgecolor="white")
    ax.axvline(gap_df["missing_hours"].median(), color="#c44e52", linestyle="--", label=f"Median={gap_df['missing_hours'].median():.0f}h")
    ax.set_title("Per-Meter Missing Hours Distribution (Jan–Sep 2024)")
    ax.set_xlabel("Missing hours out of 6,577 span hours")
    ax.set_ylabel("Number of meters (n=600)")
    ax.legend()

    plt.tight_layout()
    p1 = FIGURES_DIR / "01_data_quality_and_gaps.png"
    fig.savefig(p1)
    plt.close(fig)
    saved.append(p1)

    # --- Figure 2: Category Load Profiles & Sanctioned Normalization ---
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.6))
    mr_sub = mr[~mr["is_estimated"]].merge(meters[["meter_id", "category", "sanctioned_kw"]], on="meter_id")
    mr_sub["hour_ist"] = mr_sub["ts_start"].dt.tz_convert("Asia/Kolkata").dt.hour
    mr_sub["norm_kwh"] = mr_sub["kwh"] / mr_sub["sanctioned_kw"]

    ax = axes[0]
    diurnal = mr_sub.groupby(["category", "hour_ist"])["norm_kwh"].agg(["median", lambda s: np.quantile(s, 0.25), lambda s: np.quantile(s, 0.75)]).reset_index()
    diurnal.columns = ["category", "hour_ist", "med", "q25", "q75"]
    for cat, col in [("household", "#4c72b0"), ("commercial", "#dd8452"), ("industrial", "#55a868")]:
        d = diurnal[diurnal["category"] == cat]
        ax.plot(d["hour_ist"], d["med"], label=cat, color=col, linewidth=2)
        ax.fill_between(d["hour_ist"], d["q25"], d["q75"], color=col, alpha=0.15)
    ax.set_title("Diurnal Load Curve (Normalized by Sanctioned kW)")
    ax.set_xlabel("Hour of Day (Asia/Kolkata)")
    ax.set_ylabel("kWh / sanctioned_kw (median & IQR)")
    ax.set_xticks(range(0, 24, 3))
    ax.legend()

    ax = axes[1]
    sns.boxplot(data=sep_df, x="category", y="mean_kwh", ax=ax, showfliers=True)
    ax.set_yscale("log")
    ax.set_title("Sept Raw Mean Consumption (Unnormalized)")
    ax.set_ylabel("Mean hourly kWh (log scale)")
    ax.set_xlabel("Consumer Category")

    ax = axes[2]
    sns.boxplot(data=sep_df, x="category", y="norm_load", ax=ax, showfliers=True)
    ax.set_title("Sept Sanctioned-Normalized Load (Comparable Peers)")
    ax.set_ylabel("Mean kWh / sanctioned_kw")
    ax.set_xlabel("Consumer Category")

    plt.tight_layout()
    p2 = FIGURES_DIR / "02_category_load_profiles.png"
    fig.savefig(p2)
    plt.close(fig)
    saved.append(p2)

    # --- Figure 3: Feeder Energy Balance ---
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.2))
    ax = axes[0]
    eb_s = eb_df.sort_values("eb_gap_adj", ascending=True)
    y_pos = np.arange(len(eb_s))
    ax.barh(y_pos - 0.18, eb_s["eb_gap_raw"] * 100, height=0.35, label="Raw Energy Balance Gap (%)", color="#a1c9f4")
    ax.barh(y_pos + 0.18, eb_s["eb_gap_adj"] * 100, height=0.35, label="Completeness-Adjusted Gap (>=90% meters)", color="#d95f02")
    ax.set_yticks(y_pos)
    ax.set_yticklabels([f"{r.feeder_id} ({r.area_type}, conf={r.insp_confirmed})" for _, r in eb_s.iterrows()])
    ax.set_xlabel("Feeder Loss Gap: (E_in - Sum E_meters) / E_in (%)")
    ax.set_title("Feeder Energy Balance Gap & Confirmed Cases")
    ax.legend(loc="lower right", fontsize=8)

    ax = axes[1]
    piv = eb_monthly.pivot(index="feeder_id", columns="month", values="eb_gap_adj") * 100
    piv = piv.reindex(eb_df.sort_values("eb_gap_adj", ascending=False)["feeder_id"])
    sns.heatmap(piv, annot=True, fmt=".1f", cmap="YlOrRd", ax=ax, cbar_kws={"label": "Loss Gap (%)"})
    ax.set_title("Monthly Adjusted Energy Balance Gap (%) by Feeder")
    ax.set_xlabel("Month (IST)")
    ax.set_ylabel("Feeder ID")

    plt.tight_layout()
    p3 = FIGURES_DIR / "03_feeder_energy_balance.png"
    fig.savefig(p3)
    plt.close(fig)
    saved.append(p3)

    # --- Figure 4: Outage & Weather Context ---
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
    ax = axes[0]
    z_out = ctx["zero_hours_during_outage"]
    z_non = ctx["zero_hours_outside_outage"]
    ax.bar(["During Recorded\nOutage", "Outside Recorded\nOutage"], [z_out, z_non], color=["#4c72b0", "#c44e52"])
    ax.set_ylim(0, max(z_out, z_non) * 1.18)
    ax.set_title(f"Near-Zero Meter Hours vs. Recorded Outages (n={ctx['outage_events_2024']} events)")
    ax.set_ylabel("Meter-hours with kWh <= 0.01")
    for idx, val in enumerate([z_out, z_non]):
        pct = 100.0 * val / max(1, z_out + z_non)
        ax.text(idx, val + max(z_out, z_non) * 0.02, f"{val:,}\n({pct:.1f}%)", ha="center", va="bottom", fontsize=9)

    ax = axes[1]
    # Temperature response curve (binned temp_c vs mean norm_kwh per category)
    mr_w = mr_sub.merge(feeders[["feeder_id", "zone"]], on="feeder_id", how="left") if "feeder_id" in mr_sub else mr[~mr["is_estimated"]].merge(meters[["meter_id", "feeder_id", "category", "sanctioned_kw"]], on="meter_id").merge(feeders[["feeder_id", "zone"]], on="feeder_id")
    if "norm_kwh" not in mr_w:
        mr_w["norm_kwh"] = mr_w["kwh"] / mr_w["sanctioned_kw"]
    mr_w = mr_w.merge(weather[["zone", "ts_start", "temp_c"]], on=["zone", "ts_start"], how="inner")
    mr_w["temp_bin"] = pd.cut(mr_w["temp_c"], bins=np.arange(10, 48, 3))
    t_curve = mr_w.groupby(["category", "temp_bin"], observed=True)["norm_kwh"].mean().reset_index()
    t_curve["temp_mid"] = t_curve["temp_bin"].apply(lambda b: b.mid).astype(float)
    for cat, col in [("household", "#4c72b0"), ("commercial", "#dd8452"), ("industrial", "#55a868")]:
        d = t_curve[t_curve["category"] == cat]
        ax.plot(d["temp_mid"], d["norm_kwh"], marker="o", label=cat, color=col)
    ax.set_title("Weather Sensitivity: Temperature vs. Normalized Load")
    ax.set_xlabel("Ambient Temperature (°C)")
    ax.set_ylabel("Mean kWh / sanctioned_kw")
    ax.legend()

    plt.tight_layout()
    p4 = FIGURES_DIR / "04_outage_and_weather_context.png"
    fig.savefig(p4)
    plt.close(fig)
    saved.append(p4)

    # --- Figure 5: Confirmed Anomaly Archetypes ---
    mr_ist = mr[~mr["is_estimated"]].merge(meters[["meter_id", "category", "sanctioned_kw"]], on="meter_id")
    mr_ist["month"] = mr_ist["ts_start"].dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m")
    mr_ist = mr_ist[mr_ist["month"] >= "2024-01"]
    mr_ist["norm_kwh"] = mr_ist["kwh"] / mr_ist["sanctioned_kw"]
    cat_m_med = mr_ist.groupby(["category", "month"])["norm_kwh"].median().unstack()

    conf = insp[insp["outcome"] == "confirmed"].merge(meters, on="meter_id")
    conf_m = mr_ist[mr_ist["meter_id"].isin(conf["meter_id"])].groupby(["meter_id", "month"])["norm_kwh"].mean().unstack()
    conf_z = mr_ist[mr_ist["meter_id"].isin(conf["meter_id"])].assign(z=lambda d: (d["kwh"] <= 0.01).astype(float)).groupby(["meter_id", "month"])["z"].mean().unstack()

    groups = [
        ("Dead / Zeroed Meters", ["M000346", "M000543"]),
        ("Partial-Day / Intermittent Zeroing", ["M000037", "M000105"]),
        ("Step-Down / Gradual Bypass", ["M000299", "M000306", "M000391", "M000041", "M000181"]),
        ("High/Shape Deviation Case (M000227) & Zero-%", ["M000227"]),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(14, 9))
    months = sorted(conf_m.columns)
    for ax, (title, mids) in zip(axes.flat[:3], groups[:3]):
        for mid in mids:
            row_meta = conf[conf["meter_id"] == mid].iloc[0]
            ax.plot(months, conf_m.loc[mid, months], marker="o", linewidth=2, label=f"{mid} ({row_meta['category']}, insp {row_meta['inspected_on'].strftime('%m-%d')})")
        ax.plot(months, cat_m_med.loc["household", months], "--", color="gray", alpha=0.7, label="Household Peer Median")
        ax.plot(months, cat_m_med.loc["commercial", months], ":", color="black", alpha=0.7, label="Commercial Peer Median")
        ax.set_title(title)
        ax.set_ylabel("Mean kWh / sanctioned_kw")
        ax.tick_params(axis="x", rotation=35)
        ax.legend(fontsize=7.5)

    ax = axes[1, 1]
    for mid in ["M000346", "M000543", "M000105", "M000037"]:
        ax.plot(months, conf_z.loc[mid, months] * 100, marker="s", linewidth=2, label=f"{mid} zero-%")
    ax2 = ax.twinx()
    ax2.plot(months, conf_m.loc["M000227", months], marker="^", color="#984ea3", linewidth=2, linestyle="--", label="M000227 norm_load (right)")
    ax.set_title("Monthly Near-Zero Rate (%) + M000227 Trajectory")
    ax.set_ylabel("Near-zero hours (%)")
    ax2.set_ylabel("M000227 kWh / sanctioned_kw")
    ax.tick_params(axis="x", rotation=35)
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, fontsize=7.5, loc="upper left")

    plt.tight_layout()
    p5 = FIGURES_DIR / "05_confirmed_anomaly_archetypes.png"
    fig.savefig(p5)
    plt.close(fig)
    saved.append(p5)

    # --- Figure 6: False Positives vs Confirmed (Point-in-Time Leakage-Free) ---
    fig, axes = plt.subplots(2, 3, figsize=(15, 8.5))
    pit_eval = pit_df.merge(insp[["meter_id", "outcome"]], on="meter_id", how="left")
    pit_eval["outcome"] = pit_eval["outcome"].fillna("uninspected")
    order = ["confirmed", "false_positive", "no_issue"]
    pit_lbl = pit_eval[pit_eval["outcome"].isin(order)]

    feats_plot = [
        ("norm_peer_z", "Normalized Peer Z-Score (pre-inspection)"),
        ("zero_pct", "Near-Zero Fraction (30d pre-inspection)"),
        ("load_factor", "Load Factor (mean / max)"),
        ("night_day_ratio", "Night / Day Ratio (IST 00-05 / 10-17)"),
        ("win_change", "30d-over-prior-30d Load Change"),
    ]
    for ax, (col, title) in zip(axes.flat[:5], feats_plot):
        sns.boxplot(data=pit_lbl, x="outcome", y=col, order=order, ax=ax, showfliers=False)
        sns.stripplot(data=pit_lbl, x="outcome", y=col, order=order, ax=ax, color="black", size=4, alpha=0.65)
        ax.set_title(title)
        ax.set_xlabel("")
        if col == "win_change":
            ax.set_ylim(-1.1, 1.2)
            ax.set_title("30d-over-prior-30d Load Change (clipped at +1.2)")

    # Bottom-right panel: Vacant-house recovery false positives vs sustained confirmed drops
    ax = axes[1, 2]
    fp_vacant = ["M000076", "M000284", "M000130", "M000441"]
    fp_m = mr_ist[mr_ist["meter_id"].isin(fp_vacant)].groupby(["meter_id", "month"])["norm_kwh"].mean().unstack()
    for mid in fp_vacant:
        ax.plot(months, fp_m.loc[mid, months], marker="o", linewidth=1.8, label=f"{mid} (FP)")
    ax.plot(months, conf_m.loc["M000346", months], "--", color="#c44e52", linewidth=2, label="M000346 (Confirmed)")
    ax.set_title("False Positive Trap: Temporary Vacancy & Recovery")
    ax.set_ylabel("Mean kWh / sanctioned_kw")
    ax.tick_params(axis="x", rotation=35)
    ax.legend(fontsize=7.5)

    plt.tight_layout()
    p6 = FIGURES_DIR / "06_false_positive_vs_confirmed.png"
    fig.savefig(p6)
    plt.close(fig)
    saved.append(p6)

    # --- Figure 7: Selection Bias, Feature Correlations & Reference Baseline ---
    fig, axes = plt.subplots(2, 2, figsize=(13.5, 9))
    ax = axes[0, 0]
    insp_cat = insp.merge(meters[["meter_id", "category"]], on="meter_id")
    ct_cat = pd.crosstab(insp_cat["category"], insp_cat["outcome"])[["confirmed", "false_positive", "no_issue"]]
    ct_cat.plot(kind="bar", stacked=True, ax=ax, color=["#c44e52", "#dd8452", "#55a868"])
    ax.set_title("Selection & Label Skew by Consumer Category (n=84)")
    ax.set_ylabel("Inspection Count")
    ax.tick_params(axis="x", rotation=0)

    ax = axes[0, 1]
    corr_cols = ["norm_load", "load_factor", "hourly_cv", "night_day_ratio", "zero_pct", "zero_streak_max", "norm_peer_z", "feeder_corr", "temp_sensitivity", "week_change"]
    sns.heatmap(sep_df[corr_cols].corr(), cmap="coolwarm", center=0, annot=True, fmt=".2f", ax=ax, annot_kws={"size": 7})
    ax.set_title("Sept 2024 Feature Correlation Matrix (n=600)")

    ax = axes[1, 0]
    base_tbl = evaluate_reference_baseline(pit_df, insp)
    k_cols = ["P@10", "P@15", "P@25", "P@35"]
    for _, r in base_tbl.iterrows():
        ax.plot([10, 15, 25, 35], [r[c] for c in k_cols], marker="o", linewidth=2, label=f"{r['rule']} (PR-AUC={r['pr_auc']})")
    ax.axhline(base_tbl["base_rate"].iloc[0], color="gray", linestyle="--", label=f"Random Base Rate ({base_tbl['base_rate'].iloc[0]:.3f})")
    ax.set_title("Reference Baseline Precision@k (Inspected Set, n=84)")
    ax.set_xlabel("Inspection Capacity (k)")
    ax.set_ylabel("Precision@k")
    ax.set_ylim(0, 0.72)
    ax.legend(fontsize=7.5)

    ax = axes[1, 1]
    uninsp = sep_df[~sep_df["meter_id"].isin(set(insp["meter_id"]))].copy()
    uninsp["watch_score"] = (-uninsp["norm_peer_mad_z"]).clip(lower=0) + 5.0 * uninsp["zero_pct"] + (-uninsp["week_change"]).clip(lower=0)
    top_watch = uninsp.sort_values("watch_score", ascending=False).head(12).sort_values("watch_score", ascending=True)
    ax.barh(top_watch["meter_id"] + " (" + top_watch["feeder_id"] + ", " + top_watch["category"].str[:3] + ")", top_watch["watch_score"], color="#dd8452")
    ax.set_title("Top-12 Uninspected Watchlist Meters (Sept 2024, Heuristic)")
    ax.set_xlabel("Composite Heuristic Deviation Score")

    plt.tight_layout()
    p7 = FIGURES_DIR / "07_uninspected_watchlist_and_bias.png"
    fig.savefig(p7)
    plt.close(fig)
    saved.append(p7)

    return saved


def run_full_eda() -> dict[str, Any]:
    """Execute complete EDA and write all figures."""
    data = load_all_data()
    gap_df = analyze_gaps(data["meter_readings"])
    eb_df, eb_monthly = compute_feeder_energy_balance(data)
    ctx = analyze_outage_and_context(data)

    # Point-in-time 30d features strictly prior to each inspection date
    insp = data["inspections"]
    # Inspected_on is IST date; evaluate strictly before inspected_on 00:00 IST converted to UTC
    pit_cutoffs = {
        r["meter_id"]: pd.Timestamp(r["inspected_on"]).tz_localize("Asia/Kolkata").tz_convert("UTC")
        for _, r in insp.iterrows()
    }
    pit_df = compute_meter_window_features(
        data["meter_readings"], data["meters"], data["feeders"], data["feeder_load"], data["weather"], pit_cutoffs, window_days=30
    )

    # End-of-September 30d snapshot across all 600 meters
    sep_end = data["meter_readings"]["ts_start"].max() + pd.Timedelta(hours=1)
    sep_df = compute_meter_window_features(
        data["meter_readings"], data["meters"], data["feeders"], data["feeder_load"], data["weather"], sep_end, window_days=30
    )

    baseline_df = evaluate_reference_baseline(pit_df, insp)
    saved = generate_all_figures(data, gap_df, eb_df, eb_monthly, pit_df, sep_df, ctx)

    return {
        "data": data,
        "gap_df": gap_df,
        "eb_df": eb_df,
        "eb_monthly": eb_monthly,
        "ctx": ctx,
        "pit_df": pit_df,
        "sep_df": sep_df,
        "baseline_df": baseline_df,
        "figures": saved,
    }


if __name__ == "__main__":
    out = run_full_eda()
    s = out["data"]["summary"]
    print("=== SUMMARY ===")
    for k, v in s.items():
        print(f"  {k}: {v}")
    print("\n=== GAP SUMMARY ===")
    print(out["gap_df"][["observed_hours", "missing_hours", "gap_hours_1_2h", "gap_hours_gt2h", "max_gap_hours"]].describe().round(2))
    print("\n=== FEEDER ENERGY BALANCE ===")
    print(out["eb_df"][["feeder_id", "area_type", "avg_reporting_pct", "eb_gap_raw", "eb_gap_adj", "insp_total", "insp_confirmed"]].round(4).to_string(index=False))
    print("\n=== OUTAGE / HOLIDAY / COMPLAINT CONTEXT ===")
    for k, v in out["ctx"].items():
        if k == "holiday_norm_load":
            print("  holiday_norm_load:\n", v.round(4))
        else:
            print(f"  {k}: {v}")
    print("\n=== POINT-IN-TIME MEDIANS (30d BEFORE INSPECTED_ON) ===")
    pit_m = out["pit_df"].merge(out["data"]["inspections"][["meter_id", "outcome"]], on="meter_id")
    cols = ["norm_load", "load_factor", "hourly_cv", "night_day_ratio", "zero_pct", "zero_streak_max", "norm_peer_z", "feeder_corr", "temp_sensitivity", "week_change", "win_change"]
    print(pit_m.groupby("outcome")[cols].median().round(4).to_string())
    print("\n=== REFERENCE BASELINE BENCHMARK (n=84) ===")
    print(out["baseline_df"].to_string(index=False))
    print("\n=== FIGURES SAVED ===")
    for f in out["figures"]:
        print(" ", f)
