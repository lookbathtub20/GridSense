import re
import pandas as pd

_TZ_SUFFIX_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2}|UTC|GMT|IST)$", re.IGNORECASE)


def normalize_timestamps_to_utc(series: pd.Series, floor_hour: bool = True) -> pd.Series:
    """Parse mixed timestamps. Naive timestamps default to Asia/Kolkata; all output is UTC."""
    if series.empty:
        return pd.Series(pd.DatetimeIndex([], tz="UTC"), index=series.index)

    str_vals = series.astype(str).str.strip()
    is_missing = series.isna() | str_vals.isin(["", "nan", "NaN", "None", "NaT", "null"])
    has_tz = (~is_missing) & str_vals.str.contains(_TZ_SUFFIX_RE, regex=True, na=False)
    is_naive = (~is_missing) & (~has_tz)

    out = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns, UTC]")

    if has_tz.any():
        tz_slice = series[has_tz]
        parsed_tz = pd.to_datetime(tz_slice, errors="coerce", format="ISO8601", utc=True)
        fallback = parsed_tz.isna()
        if fallback.any():
            parsed_tz.loc[fallback] = pd.to_datetime(
                tz_slice.loc[fallback], errors="coerce", format="mixed", utc=True
            )
        out.loc[has_tz] = parsed_tz

    if is_naive.any():
        naive_slice = series[is_naive]
        parsed_naive = pd.to_datetime(naive_slice, errors="coerce", format="ISO8601")
        fallback = parsed_naive.isna()
        if fallback.any():
            parsed_naive.loc[fallback] = pd.to_datetime(
                naive_slice.loc[fallback], errors="coerce", format="mixed"
            )
        # In case a naive-looking string carried an inline tz or object dtype
        if getattr(parsed_naive.dt, "tz", None) is None:
            localized = parsed_naive.dt.tz_localize(
                "Asia/Kolkata", ambiguous="NaT", nonexistent="NaT"
            ).dt.tz_convert("UTC")
        else:
            localized = parsed_naive.dt.tz_convert("UTC")
        out.loc[is_naive] = localized

    if floor_hour:
        out = out.dt.floor("h")
    return out


def normalize_temperature_c(temp: pd.Series, unit: pd.Series) -> pd.Series:
    """Convert Fahrenheit (or Kelvin) to Celsius."""
    out = pd.to_numeric(temp, errors="coerce").astype(float)
    u = unit.astype(str).str.strip().str.upper()
    is_f = u.isin(["F", "FAHRENHEIT", "°F", "DEG_F"])
    out.loc[is_f] = (out.loc[is_f] - 32.0) * 5.0 / 9.0
    is_k = u.isin(["K", "KELVIN"])
    out.loc[is_k] = out.loc[is_k] - 273.15
    return out


def normalize_power_kw(val: pd.Series, unit: pd.Series) -> pd.Series:
    """Convert W or MW to kW."""
    out = pd.to_numeric(val, errors="coerce").astype(float)
    u = unit.astype(str).str.strip().str.lower()
    out.loc[u == "mw"] *= 1000.0
    out.loc[u == "w"] /= 1000.0
    return out


def normalize_energy_kwh(val: pd.Series, unit: pd.Series) -> pd.Series:
    """Convert Wh or MWh to kWh."""
    out = pd.to_numeric(val, errors="coerce").astype(float)
    u = unit.astype(str).str.strip().str.lower()
    out.loc[u == "mwh"] *= 1000.0
    out.loc[u == "wh"] /= 1000.0
    return out


def validate_weather_df(df: pd.DataFrame) -> tuple[pd.DataFrame, list[tuple[pd.DataFrame, str]]]:
    """Normalize and partition weather rows into clean deduplicated DataFrame + quarantined batches."""
    work = df.copy()
    work["ts_start"] = normalize_timestamps_to_utc(work["timestamp"], floor_hour=True)

    quarantined: list[tuple[pd.DataFrame, str]] = []
    bad_ts = work["ts_start"].isna()
    if bad_ts.any():
        quarantined.append((df.loc[bad_ts], "invalid_timestamp"))

    work["temp_c"] = normalize_temperature_c(work["temp"], work["unit"])
    work["humidity_pct"] = pd.to_numeric(work["humidity_pct"], errors="coerce")

    bad_val = (~bad_ts) & (
        work["temp_c"].isna()
        | (work["temp_c"] < -20.0)
        | (work["temp_c"] > 60.0)
        | work["humidity_pct"].isna()
        | (work["humidity_pct"] < 0.0)
        | (work["humidity_pct"] > 100.0)
    )
    if bad_val.any():
        quarantined.append((df.loc[bad_val], "impossible_weather_value"))

    clean = work.loc[~bad_ts & ~bad_val, ["zone", "ts_start", "temp_c", "humidity_pct"]].copy()
    clean["zone"] = clean["zone"].astype(str).str.strip()
    clean = clean.drop_duplicates(subset=["zone", "ts_start"], keep="last")
    return clean, quarantined


def validate_feeder_load_df(
    df: pd.DataFrame,
    valid_feeders: set[str] | None = None,
) -> tuple[pd.DataFrame, list[tuple[pd.DataFrame, str]]]:
    """Normalize and partition feeder load rows into clean deduplicated DataFrame + quarantined batches."""
    work = df.copy()
    work["feeder_id"] = work["feeder_id"].astype(str).str.strip()
    work["ts_start"] = normalize_timestamps_to_utc(work["timestamp"], floor_hour=True)
    work["load_kw"] = normalize_power_kw(work["load_kw"], work["unit"])

    quarantined: list[tuple[pd.DataFrame, str]] = []
    bad_feeder = ~work["feeder_id"].isin(valid_feeders) if valid_feeders is not None else pd.Series(False, index=work.index)
    if bad_feeder.any():
        quarantined.append((df.loc[bad_feeder], "unknown_feeder_id"))

    bad_ts = (~bad_feeder) & work["ts_start"].isna()
    if bad_ts.any():
        quarantined.append((df.loc[bad_ts], "invalid_timestamp"))

    bad_val = (~bad_feeder) & (~bad_ts) & (
        work["load_kw"].isna() | (work["load_kw"] < 0.0) | (work["load_kw"] > 2000.0)
    )
    if bad_val.any():
        quarantined.append((df.loc[bad_val], "impossible_load_kw"))

    clean = work.loc[~bad_feeder & ~bad_ts & ~bad_val, ["feeder_id", "ts_start", "load_kw"]].copy()
    clean = clean.drop_duplicates(subset=["feeder_id", "ts_start"], keep="last")
    clean["is_estimated"] = False
    return clean, quarantined


def validate_meter_readings_chunk(
    chunk: pd.DataFrame,
    valid_meters: set[str],
    sanctioned_map: dict[str, float],
) -> tuple[pd.DataFrame, list[tuple[pd.DataFrame, str]]]:
    """Normalize and partition a meter readings chunk into clean deduplicated DataFrame + quarantined batches."""
    work = chunk.copy()
    work["meter_id"] = work["meter_id"].astype(str).str.strip().str.upper()
    work["ts_start"] = normalize_timestamps_to_utc(work["reading_ts"], floor_hour=True)
    work["kwh"] = normalize_energy_kwh(work["value"], work["unit"])

    quarantined: list[tuple[pd.DataFrame, str]] = []
    bad_meter = ~work["meter_id"].isin(valid_meters)
    if bad_meter.any():
        quarantined.append((chunk.loc[bad_meter], "unknown_meter_id"))

    bad_ts = (~bad_meter) & work["ts_start"].isna()
    if bad_ts.any():
        quarantined.append((chunk.loc[bad_ts], "invalid_timestamp"))

    max_allowed = work["meter_id"].map(sanctioned_map).fillna(50.0) * 3.0
    bad_val = (~bad_meter) & (~bad_ts) & (
        work["kwh"].isna() | (work["kwh"] < 0.0) | (work["kwh"] > max_allowed)
    )
    if bad_val.any():
        quarantined.append((chunk.loc[bad_val], "impossible_kwh"))

    clean = work.loc[~bad_meter & ~bad_ts & ~bad_val].copy()
    clean = clean.drop_duplicates(subset=["meter_id", "ts_start"], keep="last")
    clean["is_estimated"] = clean["quality"].astype(str).str.lower().eq("estimated")
    return clean[["meter_id", "ts_start", "kwh", "is_estimated"]], quarantined
