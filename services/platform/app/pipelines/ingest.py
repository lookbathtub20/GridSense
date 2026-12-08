import argparse
from datetime import datetime, timezone
import io
import os
from pathlib import Path
import uuid
import pandas as pd
from sqlalchemy import create_engine, text

from app.core.config import settings
from app.pipelines.bronze_storage import BronzeStorageClient
from app.pipelines.cleaning import (
    normalize_timestamps_to_utc,
    validate_feeder_load_df,
    validate_meter_readings_chunk,
    validate_weather_df,
)

RAW_DIR = Path(os.getenv("RAW_DIR", "/data/raw"))

STATIC_BLOBS = [
    ("feeders", "feeders.csv", "raw/static/feeders.csv"),
    ("meters", "meters.csv", "raw/static/meters.csv"),
    ("crews", "crews.csv", "raw/static/crews.csv"),
    ("inspections", "inspections.csv", "raw/static/inspections.csv"),
    ("outage_events", "outage_events.csv", "raw/static/outage_events.csv"),
    ("complaints", "complaints.csv", "raw/static/complaints.csv"),
]


def log_quarantine(conn, source_file: str, df_bad: pd.DataFrame, reason: str) -> int:
    """Persist rejected rows into public.quarantine_rows without silent drops."""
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
        text(
            """
            INSERT INTO public.quarantine_rows (source_file, row_number, reason, raw_row)
            VALUES (:source_file, :row_number, :reason, :raw_row)
            """
        ),
        records,
    )
    return len(records)


def clear_quarantine_for_file(conn, source_file: str) -> None:
    """Ensure re-ingesting a source file never duplicates quarantine rows."""
    conn.execute(
        text("DELETE FROM public.quarantine_rows WHERE source_file = :source_file"),
        {"source_file": source_file},
    )


def land_raw_to_bronze(
    raw_dir: Path,
    bronze: BronzeStorageClient,
    db_engine,
) -> dict[str, dict]:
    """Upload raw files from data/raw/ to Azurite gridsense-bronze with SHA-256 deduplication."""
    manifest: dict[str, dict] = {}
    targets: list[tuple[str, Path, str]] = []

    for dataset, filename, blob_path in STATIC_BLOBS:
        targets.append((dataset, raw_dir / filename, blob_path))

    targets.append(("weather", raw_dir / "weather_raw.csv.gz", "raw/weather/weather_raw.csv.gz"))
    targets.append(("feeder_load", raw_dir / "feeder_load_raw.csv.gz", "raw/feeder_load/feeder_load_raw.csv.gz"))

    meter_files = sorted((raw_dir / "meter_readings").glob("meter_readings_raw_*.csv.gz"))
    for fp in meter_files:
        targets.append(("meter_readings", fp, f"raw/meter_readings/{fp.name}"))

    for dataset, local_path, blob_path in targets:
        if not local_path.exists():
            raise FileNotFoundError(f"Missing raw file: {local_path}")
        res = bronze.upload_raw_file(local_path, blob_path, dataset=dataset, db_engine=db_engine)
        manifest[blob_path] = {
            "dataset": dataset,
            "filename": local_path.name,
            "sha256_hash": res.sha256_hash,
            "status": res.status,
            "skipped": res.skipped,
        }
        print(f"Bronze [{res.status}]: {blob_path} ({res.file_size_bytes:,} bytes)")

    return manifest


def ingest_static_from_bronze(
    db_engine,
    bronze: BronzeStorageClient,
) -> tuple[set[str], set[str], dict[str, float]]:
    """Stream static reference & operational CSVs from Azurite Bronze into Silver tables."""
    with db_engine.begin() as conn:
        # 1. Feeders
        df_f = pd.read_csv(bronze.open_blob_stream("raw/static/feeders.csv"))
        df_f["feeder_id"] = df_f["feeder_id"].astype(str).str.strip()
        conn.execute(
            text(
                """
                INSERT INTO public.feeders (feeder_id, zone, rated_kw, area_type, areas)
                VALUES (:feeder_id, :zone, :rated_kw, :area_type, :areas)
                ON CONFLICT (feeder_id) DO UPDATE SET
                    zone = EXCLUDED.zone,
                    rated_kw = EXCLUDED.rated_kw,
                    area_type = EXCLUDED.area_type,
                    areas = EXCLUDED.areas
                """
            ),
            df_f[["feeder_id", "zone", "rated_kw", "area_type", "areas"]].to_dict(orient="records"),
        )
        valid_feeders = set(df_f["feeder_id"])

        # 2. Meters
        df_m = pd.read_csv(bronze.open_blob_stream("raw/static/meters.csv"))
        df_m["meter_id"] = df_m["meter_id"].astype(str).str.strip().str.upper()
        df_m["feeder_id"] = df_m["feeder_id"].astype(str).str.strip()
        conn.execute(
            text(
                """
                INSERT INTO public.meters (meter_id, feeder_id, category, sanctioned_kw, install_date, locality)
                VALUES (:meter_id, :feeder_id, :category, :sanctioned_kw, :install_date, :locality)
                ON CONFLICT (meter_id) DO UPDATE SET
                    feeder_id = EXCLUDED.feeder_id,
                    category = EXCLUDED.category,
                    sanctioned_kw = EXCLUDED.sanctioned_kw,
                    install_date = EXCLUDED.install_date,
                    locality = EXCLUDED.locality
                """
            ),
            df_m.to_dict(orient="records"),
        )
        valid_meters = set(df_m["meter_id"])
        sanctioned_map = dict(zip(df_m["meter_id"], df_m["sanctioned_kw"].astype(float)))

        # 3. Crews
        df_c = pd.read_csv(bronze.open_blob_stream("raw/static/crews.csv"))
        conn.execute(
            text(
                """
                INSERT INTO public.crews (crew_id, zone, skill, status, base)
                VALUES (:crew_id, :zone, :skill, :status, :base)
                ON CONFLICT (crew_id) DO UPDATE SET
                    zone = EXCLUDED.zone,
                    skill = EXCLUDED.skill,
                    status = EXCLUDED.status,
                    base = EXCLUDED.base
                """
            ),
            df_c.to_dict(orient="records"),
        )

        # 4. Inspections
        df_i = pd.read_csv(bronze.open_blob_stream("raw/static/inspections.csv"))
        conn.execute(
            text(
                """
                INSERT INTO public.inspection_labels (inspection_id, meter_id, inspected_on, outcome, inspector)
                VALUES (:inspection_id, :meter_id, :inspected_on, :outcome, :inspector)
                ON CONFLICT (inspection_id) DO NOTHING
                """
            ),
            df_i.to_dict(orient="records"),
        )

        # 5. Outage events
        df_o = pd.read_csv(bronze.open_blob_stream("raw/static/outage_events.csv"))
        df_o["start_ts"] = normalize_timestamps_to_utc(df_o["start_ts"], floor_hour=False)
        df_o["end_ts"] = normalize_timestamps_to_utc(df_o["end_ts"], floor_hour=False)
        df_o["planned"] = df_o["planned"].astype(bool)
        df_o = df_o.where(pd.notnull(df_o), None)
        conn.execute(
            text(
                """
                INSERT INTO public.outage_events (event_id, feeder_id, start_ts, end_ts, cause, planned)
                VALUES (:event_id, :feeder_id, :start_ts, :end_ts, :cause, :planned)
                ON CONFLICT (event_id) DO NOTHING
                """
            ),
            df_o.to_dict(orient="records"),
        )

        # 6. Complaints
        df_cmp = pd.read_csv(bronze.open_blob_stream("raw/static/complaints.csv"))
        df_cmp["received_ts"] = normalize_timestamps_to_utc(df_cmp["received_ts"], floor_hour=False)
        df_cmp = df_cmp.where(pd.notnull(df_cmp), None)
        conn.execute(
            text(
                """
                INSERT INTO public.complaints (complaint_id, received_ts, channel, consumer_ref, area_text, text)
                VALUES (:complaint_id, :received_ts, :channel, :consumer_ref, :area_text, :text)
                ON CONFLICT (complaint_id) DO NOTHING
                """
            ),
            df_cmp.to_dict(orient="records"),
        )

    for _, _, blob_path in STATIC_BLOBS:
        bronze.update_manifest_status(db_engine, blob_path, "processed")

    return valid_feeders, valid_meters, sanctioned_map


def ingest_weather_from_bronze(db_engine, bronze: BronzeStorageClient) -> tuple[int, int]:
    blob_path = "raw/weather/weather_raw.csv.gz"
    fname = "weather_raw.csv.gz"
    df = pd.read_csv(bronze.open_blob_stream(blob_path), compression="gzip")
    clean, quarantined = validate_weather_df(df)

    q_count = 0
    with db_engine.begin() as conn:
        clear_quarantine_for_file(conn, fname)
        for bad_df, reason in quarantined:
            q_count += log_quarantine(conn, fname, bad_df, reason)
        if not clean.empty:
            conn.execute(
                text(
                    """
                    INSERT INTO public.weather (zone, ts_start, temp_c, humidity_pct)
                    VALUES (:zone, :ts_start, :temp_c, :humidity_pct)
                    ON CONFLICT (zone, ts_start) DO UPDATE SET
                        temp_c = EXCLUDED.temp_c,
                        humidity_pct = EXCLUDED.humidity_pct
                    """
                ),
                clean.to_dict(orient="records"),
            )

    bronze.update_manifest_status(
        db_engine, blob_path, "processed", rows_in=len(df), rows_quarantined=q_count
    )
    return len(clean), q_count


def ingest_feeder_load_from_bronze(
    db_engine,
    bronze: BronzeStorageClient,
    valid_feeders: set[str],
) -> tuple[int, int]:
    blob_path = "raw/feeder_load/feeder_load_raw.csv.gz"
    fname = "feeder_load_raw.csv.gz"
    df = pd.read_csv(bronze.open_blob_stream(blob_path), compression="gzip")
    clean, quarantined = validate_feeder_load_df(df, valid_feeders=valid_feeders)

    q_count = 0
    with db_engine.begin() as conn:
        clear_quarantine_for_file(conn, fname)
        for bad_df, reason in quarantined:
            q_count += log_quarantine(conn, fname, bad_df, reason)
        if not clean.empty:
            conn.execute(
                text(
                    """
                    INSERT INTO public.clean_load (feeder_id, ts_start, load_kw, is_estimated)
                    VALUES (:feeder_id, :ts_start, :load_kw, :is_estimated)
                    ON CONFLICT (feeder_id, ts_start) DO UPDATE SET
                        load_kw = EXCLUDED.load_kw,
                        is_estimated = EXCLUDED.is_estimated
                    """
                ),
                clean.to_dict(orient="records"),
            )

    bronze.update_manifest_status(
        db_engine, blob_path, "processed", rows_in=len(df), rows_quarantined=q_count
    )
    return len(clean), q_count


def ingest_meter_readings_from_bronze(
    db_engine,
    bronze: BronzeStorageClient,
    valid_meters: set[str],
    sanctioned_map: dict[str, float],
    blob_paths: list[str],
) -> tuple[int, int]:
    total_clean = 0
    total_quarantined = 0

    raw_conn = db_engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        cur.execute(
            """
            CREATE TEMP TABLE tmp_meter_readings (
                meter_id TEXT,
                ts_start TIMESTAMPTZ,
                kwh DOUBLE PRECISION,
                is_estimated BOOLEAN
            ) ON COMMIT PRESERVE ROWS;
            """
        )
        raw_conn.commit()

        for blob_path in sorted(blob_paths):
            fname = os.path.basename(blob_path)
            print(f"Streaming from Azurite Bronze: {blob_path}...")
            with db_engine.begin() as qconn:
                clear_quarantine_for_file(qconn, fname)

            file_raw = 0
            file_clean = 0
            file_quarantined = 0

            stream = bronze.open_blob_stream(blob_path)
            for chunk in pd.read_csv(stream, compression="gzip", chunksize=200_000):
                file_raw += len(chunk)
                clean, quarantined = validate_meter_readings_chunk(chunk, valid_meters, sanctioned_map)

                if quarantined:
                    with db_engine.begin() as qconn:
                        for bad_df, reason in quarantined:
                            cnt = log_quarantine(qconn, fname, bad_df, reason)
                            file_quarantined += cnt
                            total_quarantined += cnt

                if clean.empty:
                    continue

                buf = io.StringIO()
                clean[["meter_id", "ts_start", "kwh", "is_estimated"]].to_csv(
                    buf, index=False, header=False
                )
                buf.seek(0)

                cur.execute("TRUNCATE tmp_meter_readings;")
                cur.copy_expert("COPY tmp_meter_readings FROM STDIN WITH (FORMAT csv)", buf)
                cur.execute(
                    """
                    INSERT INTO public.meter_readings (meter_id, ts_start, kwh, is_estimated)
                    SELECT meter_id, ts_start, kwh, is_estimated FROM tmp_meter_readings
                    ON CONFLICT (meter_id, ts_start) DO UPDATE SET
                        kwh = EXCLUDED.kwh,
                        is_estimated = EXCLUDED.is_estimated;
                    """
                )
                raw_conn.commit()
                file_clean += len(clean)
                total_clean += len(clean)

            bronze.update_manifest_status(
                db_engine,
                blob_path,
                "processed",
                rows_in=file_raw,
                rows_quarantined=file_quarantined,
            )
            print(f"  {fname}: clean={file_clean:,}, quarantined={file_quarantined:,}")
    finally:
        raw_conn.close()

    return total_clean, total_quarantined


def refresh_gold_layer(db_engine) -> None:
    """Refresh materialized Gold tables (gold.meter_features)."""
    with db_engine.begin() as conn:
        conn.execute(text("SELECT gold.refresh_meter_features();"))


def print_summary(db_engine) -> None:
    with db_engine.connect() as conn:
        print("\n=== MEDALLION INGESTION SUMMARY ===")
        for tbl in [
            "bronze.blob_manifest",
            "public.feeders",
            "public.meters",
            "public.crews",
            "public.inspection_labels",
            "public.outage_events",
            "public.complaints",
            "public.weather",
            "public.clean_load",
            "public.meter_readings",
            "public.quarantine_rows",
            "gold.meter_features",
        ]:
            cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar()
            print(f"  {tbl:<25}: {cnt:,}")

        print("\n=== QUARANTINE BREAKDOWN ===")
        rows = conn.execute(
            text(
                """
                SELECT source_file, reason, COUNT(*) AS cnt
                FROM public.quarantine_rows
                GROUP BY source_file, reason
                ORDER BY source_file, cnt DESC
                """
            )
        ).fetchall()
        for r in rows:
            print(f"  {r[0]:<35} | {r[1]:<25} | {r[2]:,}")


def run_ingestion(
    raw_dir: Path = RAW_DIR,
    force: bool = False,
    db_engine=None,
    bronze: BronzeStorageClient | None = None,
) -> str:
    db_engine = db_engine or create_engine(settings.database_url)
    bronze = bronze or BronzeStorageClient()
    run_id = f"ingest-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"

    with db_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO bronze.pipeline_runs (run_id, pipeline_name, status, started_at)
                VALUES (:run_id, 'medallion-ingest', 'running', now())
                """
            ),
            {"run_id": run_id},
        )

    try:
        print("1/5 Landing raw data into Azurite Bronze (gridsense-bronze)...")
        manifest = land_raw_to_bronze(raw_dir, bronze, db_engine)

        # Skip Silver reload only if all blobs were duplicate-skipped and already processed and not --force
        all_skipped = all(info["skipped"] for info in manifest.values())
        if all_skipped and not force:
            with db_engine.connect() as conn:
                unprocessed = conn.execute(
                    text("SELECT COUNT(*) FROM bronze.blob_manifest WHERE status != 'processed'")
                ).scalar()
                meter_cnt = conn.execute(text("SELECT COUNT(*) FROM public.meter_readings")).scalar()
            if unprocessed == 0 and meter_cnt > 0:
                print("All Bronze blobs already landed & processed (SHA-256 unchanged). Skipping duplicate reload.")
                with db_engine.begin() as conn:
                    conn.execute(
                        text(
                            """
                            UPDATE bronze.pipeline_runs
                            SET status = 'skipped', finished_at = now()
                            WHERE run_id = :run_id
                            """
                        ),
                        {"run_id": run_id},
                    )
                print_summary(db_engine)
                return run_id

        print("2/5 Streaming static tables from Azurite Bronze to Silver...")
        valid_feeders, valid_meters, sanctioned_map = ingest_static_from_bronze(db_engine, bronze)

        print("3/5 Streaming weather from Azurite Bronze to Silver...")
        w_clean, w_q = ingest_weather_from_bronze(db_engine, bronze)

        print("4/5 Streaming feeder load from Azurite Bronze to Silver...")
        fl_clean, fl_q = ingest_feeder_load_from_bronze(db_engine, bronze, valid_feeders)

        print("5/5 Streaming monthly meter readings (~3.86M rows) via COPY...")
        mr_blobs = [bp for bp, info in manifest.items() if info["dataset"] == "meter_readings"]
        mr_clean, mr_q = ingest_meter_readings_from_bronze(
            db_engine, bronze, valid_meters, sanctioned_map, mr_blobs
        )

        print("Refreshing Gold layer (gold.meter_features)...")
        refresh_gold_layer(db_engine)

        total_in = w_clean + w_q + fl_clean + fl_q + mr_clean + mr_q
        total_q = w_q + fl_q + mr_q
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE bronze.pipeline_runs
                    SET status = 'succeeded',
                        finished_at = now(),
                        rows_in = :rows_in,
                        rows_quarantined = :rows_quarantined
                    WHERE run_id = :run_id
                    """
                ),
                {"run_id": run_id, "rows_in": total_in, "rows_quarantined": total_q},
            )
        print_summary(db_engine)
        return run_id
    except Exception as exc:
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE bronze.pipeline_runs
                    SET status = 'failed', finished_at = now(), detail = jsonb_build_object('error', :err)
                    WHERE run_id = :run_id
                    """
                ),
                {"run_id": run_id, "err": str(exc)},
            )
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="GridSense Azurite Bronze -> Silver/Gold ingestion")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--force", action="store_true", help="Force re-processing of already-processed blobs")
    args = parser.parse_args()
    run_ingestion(raw_dir=args.raw_dir, force=args.force)


if __name__ == "__main__":
    main()
