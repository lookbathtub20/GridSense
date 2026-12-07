import pandas as pd
from app.pipelines.cleaning import (
    normalize_energy_kwh,
    normalize_power_kw,
    normalize_temperature_c,
    normalize_timestamps_to_utc,
)

def test_timestamp_normalization():
    s = pd.Series(["2024-01-01T05:30:00+05:30", "2024-01-01 05:30", "bad_date"])
    res = normalize_timestamps_to_utc(s)
    assert res.iloc[0] == pd.Timestamp("2024-01-01T00:00:00Z")
    assert res.iloc[1] == pd.Timestamp("2024-01-01T00:00:00Z")
    assert pd.isna(res.iloc[2])

def test_unit_conversions():
    assert normalize_temperature_c(pd.Series([68.0, 20.0]), pd.Series(["F", "C"])).tolist() == [20.0, 20.0]
    assert normalize_power_kw(pd.Series([1.5, 500.0, 10.0]), pd.Series(["MW", "W", "kW"])).tolist() == [1500.0, 0.5, 10.0]
    assert normalize_energy_kwh(pd.Series([500.0, 1.0]), pd.Series(["Wh", "kWh"])).tolist() == [0.5, 1.0]