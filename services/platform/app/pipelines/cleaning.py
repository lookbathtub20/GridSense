import pandas as pd

def normalize_timestamps_to_utc(series: pd.Series, floor_hour: bool = True) -> pd.Series:
    """Parse mixed timestamps. Naive timestamps are assumed Asia/Kolkata; all output is UTC."""
    parsed = pd.to_datetime(series, errors="coerce", format="mixed", utc=False)
    
    # Handle mixed tz-aware and tz-naive strings safely
    def _to_utc(val):
        if pd.isna(val):
            return pd.NaT
        ts = pd.Timestamp(val)
        if ts.tzinfo is None:
            ts = ts.tz_localize("Asia/Kolkata", ambiguous="NaT", nonexistent="NaT")
        return ts.tz_convert("UTC")

    utc_series = parsed.map(_to_utc)
    utc_series = pd.to_datetime(utc_series, utc=True, errors="coerce")
    if floor_hour:
        utc_series = utc_series.dt.floor("h")
    return utc_series

def normalize_temperature_c(temp: pd.Series, unit: pd.Series) -> pd.Series:
    """Convert Fahrenheit to Celsius where unit is F."""
    out = pd.to_numeric(temp, errors="coerce").astype(float)
    is_f = unit.astype(str).str.strip().str.upper().isin(["F", "FAHRENHEIT", "°F"])
    out.loc[is_f] = (out.loc[is_f] - 32.0) * 5.0 / 9.0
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