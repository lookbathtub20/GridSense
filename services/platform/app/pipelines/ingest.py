import glob
import io
import os
import pandas as pd
from sqlalchemy import create_engine, text
from app.core.config import settings
from app.pipelines.cleaning import (
    normalize_energy_kwh,
    normalize_power_kw,
    normalize_temperature_c,
    normalize_timestamps_to_utc,
)

RAW_DIR = os.getenv("RAW_DIR", "/data/raw")
engine = create_engine(settings.database_url)


def log_quarantine(conn, source_file: str, df_bad: pd.DataFrame, reason: str) -> int:
    if df_bad.empty:
        return 0
    records = [
        {
            "source_file": source_file,
            "row_number": int(idx) + 2,
            "reason": reason,
            "raw_row": row.to_json(),
        }
        for idx, row in df_bad.iterrows()
    ]
    conn.execute(
        text("""
            INSERT INTO quarantine_rows (source_file, row_number, reason, raw_row)
            VALUES (:source_file, :row_number, :reason, :raw_row)
        """),
        records,
    )
    return len(records)


def ingest_static_tables(conn) -> tuple[set[str], dict[str, float]]:
    # 1. Feeders
    df = pd.read_csv(f"{RAW_DIR}/feeders.csv")
    conn.execute(text("""
        INSERT INTO feeders (feeder_id, zone, rated_kw, area_type, areas)
        VALUES (:feeder_id, :zone, :rated_kw, :area_type, :areas)
        ON CONFLICT (feeder_id) DO UPDATE SET
            zone = EXCLUDED.zone, rated_kw = EXCLUDED.rated_kw,
            area_type = EXCLUDED.area_type, areas = EXCLUDED.areas
    """), df[["feeder_id", "zone", "rated_kw", "area_type", "areas"]].to_dict(orient="records"))

    # 2. Meters
    df_m = pd.read_csv(f"{RAW_DIR}/meters.csv")
    conn.execute(text("""
        INSERT INTO meters (meter_id, feeder_id, category, sanctioned_kw, install_date, locality)
        VALUES (:meter_id, :feeder_id, :category, :sanctioned_kw, :install_date, :locality)
        ON CONFLICT (meter_id) DO UPDATE SET
            feeder_id = EXCLUDED.feeder_id, category = EXCLUDED.category,
            sanctioned_kw = EXCLUDED.sanctioned_kw
    """), df_m.to_dict(orient="records"))
    valid_meters = set(df_m["meter_id"].astype(str))
    sanctioned_map = dict(zip(df_m["meter_id"].astype(str), df_m["sanctioned_kw"].astype(float)))

    # 3. Crews
    df_c = pd.read_csv(f"{RAW_DIR}/crews.csv")
    conn.execute(text("""
        INSERT INTO crews (crew_id, zone, skill, status, base)
        VALUES (:crew_id, :zone, :skill, :status, :base)
        ON CONFLICT (crew_id) DO UPDATE SET status = EXCLUDED.status
    """), df_c.to_dict(orient="records"))

    # 4. Inspections
    df_i = pd.read_csv(f"{RAW_DIR}/inspections.csv")
    conn.execute(text("""
        INSERT INTO inspection_labels (inspection_id, meter_id, inspected_on, outcome, inspector)
        VALUES (:inspection_id, :meter_id, :inspected_on, :outcome, :inspector)
        ON CONFLICT (inspection_id) DO NOTHING
    """), df_i.to_dict(orient="records"))

    # 5. Outage Events
    df_o = pd.read_csv(f"{RAW_DIR}/outage_events.csv")
    df_o["start_ts"] = normalize_timestamps_to_utc(df_o["start_ts"], floor_hour=False)
    df_o["end_ts"] = normalize_timestamps_to_utc(df_o["end_ts"], floor_hour=False)
    df_o["planned"] = df_o["planned"].astype(bool)
    df_o = df_o.where(pd.notnull(df_o), None)
    conn.execute(text("""
        INSERT INTO outage_events (event_id, feeder_id, start_ts, end_ts, cause, planned)
        VALUES (:event_id, :feeder_id, :start_ts, :end_ts, :cause, :planned)
        ON CONFLICT (event_id) DO NOTHING
    """), df_o.to_dict(orient="records"))

    # 6. Complaints
    df_cmp = pd.read_csv(f"{RAW_DIR}/complaints.csv")
    df_cmp["received_ts"] = normalize_timestamps_to_utc(df_cmp["received_ts"], floor_hour=False)
    df_cmp = df_cmp.where(pd.notnull(df_cmp), None)
    conn.execute(text("""
        INSERT INTO complaints (complaint_id, received_ts, channel, consumer_ref, area_text, text)
        VALUES (:complaint_id, :received_ts, :channel, :consumer_ref, :area_text, :text)
        ON CONFLICT (complaint_id) DO NOTHING
    """), df_cmp.to_dict(orient="records"))

    return valid_meters, sanctioned_map


def ingest_weather(conn):
    fname = "weather_raw.csv.gz"
    df = pd.read_csv(f"{RAW_DIR}/{fname}")
    df["ts_start"] = normalize_timestamps_to_utc(df["timestamp"], floor_hour=True)

    bad_ts = df[df["ts_start"].isna()]
    log_quarantine(conn, fname, bad_ts, "invalid_timestamp")
    df = df.drop(bad_ts.index)

    df["temp_c"] = normalize_temperature_c(df["temp"], df["unit"])
    df["humidity_pct"] = pd.to_numeric(df["humidity_pct"], errors="coerce")

    bad_val = df[
        df["temp_c"].isna()
        | (df["temp_c"] < -20)
        | (df["temp_c"] > 60)
        | df["humidity_pct"].isna()
        | (df["humidity_pct"] < 0)
        | (df["humidity_pct"] > 100)
    ]
    log_quarantine(conn, fname, bad_val, "impossible_weather_value")
    df = df.drop(bad_val.index)

    df = df.drop_duplicates(subset=["zone", "ts_start"], keep="last")
    conn.execute(text("""
        INSERT INTO weather (zone, ts_start, temp_c, humidity_pct)
        VALUES (:zone, :ts_start, :temp_c, :humidity_pct)
        ON CONFLICT (zone, ts_start) DO UPDATE SET
            temp_c = EXCLUDED.temp_c, humidity_pct = EXCLUDED.humidity_pct
    """), df[["zone", "ts_start", "temp_c", "humidity_pct"]].to_dict(orient="records"))


def ingest_feeder_load(conn):
    fname = "feeder_load_raw.csv.gz"
    df = pd.read_csv(f"{RAW_DIR}/{fname}")
    df["ts_start"] = normalize_timestamps_to_utc(df["timestamp"], floor_hour=True)

    bad_ts = df[df["ts_start"].isna()]
    log_quarantine(conn, fname, bad_ts, "invalid_timestamp")
    df = df.drop(bad_ts.index)

    df["load_kw"] = normalize_power_kw(df["load_kw"], df["unit"])
    bad_val = df[df["load_kw"].isna() | (df["load_kw"] < 0) | (df["load_kw"] > 2000)]
    log_quarantine(conn, fname, bad_val, "impossible_load_kw")
    df = df.drop(bad_val.index)

    df = df.drop_duplicates(subset=["feeder_id", "ts_start"], keep="last")
    df["is_estimated"] = False
    conn.execute(text("""
        INSERT INTO clean_load (feeder_id, ts_start, load_kw, is_estimated)
        VALUES (:feeder_id, :ts_start, :load_kw, :is_estimated)
        ON CONFLICT (feeder_id, ts_start) DO UPDATE SET
            load_kw = EXCLUDED.load_kw, is_estimated = EXCLUDED.is_estimated
    """), df[["feeder_id", "ts_start", "load_kw", "is_estimated"]].to_dict(orient="records"))


def ingest_meter_readings(valid_meters: set[str], sanctioned_map: dict[str, float]):
    files = sorted(glob.glob(f"{RAW_DIR}/meter_readings/meter_readings_raw_*.csv.gz"))
    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        cur.execute("""
            CREATE TEMP TABLE tmp_meter_readings (
                meter_id TEXT,
                ts_start TIMESTAMPTZ,
                kwh DOUBLE PRECISION,
                is_estimated BOOLEAN
            ) ON COMMIT PRESERVE ROWS;
        """)
        raw_conn.commit()

        for fpath in files:
            fname = os.path.basename(fpath)
            print(f"Processing {fname}...")
            for chunk in pd.read_csv(fpath, chunksize=200_000):
                chunk["meter_id"] = chunk["meter_id"].astype(str).str.strip().str.upper()
                chunk["ts_start"] = normalize_timestamps_to_utc(chunk["reading_ts"], floor_hour=True)
                chunk["kwh"] = normalize_energy_kwh(chunk["value"], chunk["unit"])

                # Identify bad rows
                bad_meter = ~chunk["meter_id"].isin(valid_meters)
                bad_ts = chunk["ts_start"].isna()
                max_allowed = chunk["meter_id"].map(sanctioned_map).fillna(50.0) * 3.0
                bad_val = chunk["kwh"].isna() | (chunk["kwh"] < 0) | (chunk["kwh"] > max_allowed)

                with engine.begin() as qconn:
                    log_quarantine(qconn, fname, chunk[bad_meter], "unknown_meter_id")
                    log_quarantine(qconn, fname, chunk[~bad_meter & bad_ts], "invalid_timestamp")
                    log_quarantine(qconn, fname, chunk[~bad_meter & ~bad_ts & bad_val], "impossible_kwh")

                clean = chunk[~bad_meter & ~bad_ts & ~bad_val].copy()
                clean = clean.drop_duplicates(subset=["meter_id", "ts_start"], keep="last")
                clean["is_estimated"] = clean["quality"].astype(str).str.lower().eq("estimated")

                if clean.empty:
                    continue

                # Fast COPY into temp table, then idempotent upsert
                buf = io.StringIO()
                clean[["meter_id", "ts_start", "kwh", "is_estimated"]].to_csv(buf, index=False, header=False)
                buf.seek(0)

                cur.execute("TRUNCATE tmp_meter_readings;")
                cur.copy_expert("COPY tmp_meter_readings FROM STDIN WITH (FORMAT csv)", buf)
                cur.execute("""
                    INSERT INTO meter_readings (meter_id, ts_start, kwh, is_estimated)
                    SELECT meter_id, ts_start, kwh, is_estimated FROM tmp_meter_readings
                    ON CONFLICT (meter_id, ts_start) DO UPDATE SET
                        kwh = EXCLUDED.kwh, is_estimated = EXCLUDED.is_estimated;
                """)
                raw_conn.commit()
    finally:
        raw_conn.close()


def print_summary():
    with engine.connect() as conn:
        print("\n=== INGESTION SUMMARY ===")
        for tbl in ["feeders", "meters", "crews", "inspection_labels", "outage_events", "complaints", "weather", "clean_load", "meter_readings", "quarantine_rows"]:
            cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar()
            print(f"  {tbl:<20}: {cnt:,}")
        print("\n=== QUARANTINE BREAKDOWN ===")
        rows = conn.execute(text("""
            SELECT source_file, reason, COUNT(*) AS cnt
            FROM quarantine_rows
            GROUP BY source_file, reason
            ORDER BY source_file, cnt DESC
        """)).fetchall()
        for r in rows:
            print(f"  {r[0]:<35} | {r[1]:<25} | {r[2]:,}")


if __name__ == "__main__":
    with engine.begin() as conn:
        print("1/4 Ingesting static tables...")
        valid_meters, sanctioned_map = ingest_static_tables(conn)
        print("2/4 Ingesting weather...")
        ingest_weather(conn)
        print("3/4 Ingesting feeder load...")
        ingest_feeder_load(conn)
    print("4/4 Ingesting 3.9M meter readings (chunked COPY)...")
    ingest_meter_readings(valid_meters, sanctioned_map)
    print_summary()