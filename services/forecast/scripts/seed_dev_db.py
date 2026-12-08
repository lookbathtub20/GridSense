"""DEV ONLY: load the cleaned load/weather exported from Colab into Postgres so the service can run before the
Platform pipeline delivers the shared tables. Never run this against the shared stack once Platform's tables exist
(it TRUNCATEs clean_load and weather).

    export DATABASE_URL=postgresql+psycopg2://postgres:<pw>@localhost:5432/gridsense
    python -m scripts.seed_dev_db --create-schema

Notes: is_estimated is set to FALSE for every row (the Colab export did not keep the flag, about 1% of hours were
interpolated); load values that are NaN (gaps > 2 h, outage hours) are simply absent.
"""
import argparse
import os
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

DDL = """
CREATE TABLE IF NOT EXISTS feeders (feeder_id TEXT PRIMARY KEY, zone TEXT NOT NULL, rated_kw DOUBLE PRECISION, area_type TEXT, areas TEXT);
CREATE TABLE IF NOT EXISTS clean_load (feeder_id TEXT NOT NULL REFERENCES feeders(feeder_id), ts_start TIMESTAMPTZ NOT NULL,
  load_kw DOUBLE PRECISION, is_estimated BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (feeder_id, ts_start));
CREATE TABLE IF NOT EXISTS weather (zone TEXT NOT NULL, ts_start TIMESTAMPTZ NOT NULL, temp_c DOUBLE PRECISION,
  humidity_pct DOUBLE PRECISION, PRIMARY KEY (zone, ts_start));
CREATE TABLE IF NOT EXISTS forecasts (feeder_id TEXT NOT NULL, target_ts TIMESTAMPTZ NOT NULL, predicted_kw DOUBLE PRECISION NOT NULL,
  model_version TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (feeder_id, target_ts, model_version));
"""


def to_utc(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return idx.tz_localize("Asia/Kolkata").tz_convert("UTC")      # source files are IST wall-clock


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev-data", default=str(Path(__file__).resolve().parents[1] / "dev_data"))
    ap.add_argument("--create-schema", action="store_true")
    a = ap.parse_args()
    d = Path(a.dev_data)
    eng = create_engine(os.environ["DATABASE_URL"])

    feeders = pd.read_csv(d / "feeders.csv")[["feeder_id", "zone", "rated_kw", "area_type", "areas"]]
    load = pd.read_csv(d / "clean_load_wide_IST.csv.gz", index_col=0, parse_dates=True)
    wx = pd.read_csv(d / "weather_wide_IST.csv.gz", index_col=0, parse_dates=True)
    load.index, wx.index = to_utc(load.index), to_utc(wx.index)

    load_long = (load.rename_axis("ts_start").reset_index().melt(id_vars="ts_start", var_name="feeder_id", value_name="load_kw")
                 .dropna(subset=["load_kw"]).assign(is_estimated=False))
    zones = [c for c in wx.columns if not c.startswith("hum_")]
    wx_long = pd.concat([pd.DataFrame({"zone": z, "ts_start": wx.index, "temp_c": wx[z].values,
                                       "humidity_pct": wx[f"hum_{z}"].values}) for z in zones])

    with eng.begin() as c:
        if a.create_schema:
            for stmt in [s for s in DDL.split(";") if s.strip()]:
                c.execute(text(stmt))
        c.execute(text("TRUNCATE clean_load, weather"))
        c.execute(text("DELETE FROM feeders WHERE feeder_id = ANY(:ids)"), {"ids": list(feeders.feeder_id)})
        feeders.to_sql("feeders", c, if_exists="append", index=False)
        load_long.to_sql("clean_load", c, if_exists="append", index=False, chunksize=20000, method="multi")
        wx_long.to_sql("weather", c, if_exists="append", index=False, chunksize=20000, method="multi")
    print(f"loaded feeders={len(feeders)} clean_load={len(load_long)} weather={len(wx_long)}")


if __name__ == "__main__":
    main()
