import httpx
from prometheus_client import Counter, Gauge
from sqlalchemy import text

ERROR_COUNT = Counter(
    "gridsense_http_errors_total",
    "Total HTTP error responses",
    ["service", "status_class", "code"],
)

DEPENDENCY_UP = Gauge(
    "gridsense_dependency_up",
    "Dependency reachability (1=up, 0=down)",
    ["dependency"],
)

MEDALLION_ROWS = Gauge(
    "gridsense_medallion_rows",
    "Row counts by medallion layer and table",
    ["layer", "table"],
)

QUARANTINE_RATIO = Gauge(
    "gridsense_quarantine_rate_ratio",
    "Ratio of quarantined rows to total ingested rows",
)

BRONZE_BLOBS_TOTAL = Gauge(
    "gridsense_bronze_blobs_total",
    "Total Bronze blobs in manifest by status",
    ["status"],
)

QUARANTINE_ROWS_TOTAL = Gauge(
    "gridsense_quarantine_rows_total",
    "Total quarantined rows by source_file and reason",
    ["source_file", "reason"],
)

FEATURE_DRIFT_PSI = Gauge(
    "gridsense_feature_drift_psi",
    "Population Stability Index (PSI) feature drift by model and feature",
    ["model", "feature"],
)


def refresh_platform_gauges(db_engine, check_azurite_fn, azurite_conn_str: str, mlflow_uri: str) -> None:
    """Safely refresh dependency and medallion gauges without failing /metrics."""
    for status_label in ("landed", "duplicate_skipped", "processed"):
        BRONZE_BLOBS_TOTAL.labels(status=status_label).set(0)

    pg_ok = False
    try:
        with db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            pg_ok = True

            silver_tables = ["feeders", "meters", "meter_readings", "clean_load", "weather"]
            silver_total = 0
            for tbl in silver_tables:
                cnt = int(conn.execute(text(f"SELECT COUNT(*) FROM public.{tbl}")).scalar() or 0)
                MEDALLION_ROWS.labels(layer="silver", table=tbl).set(cnt)
                if tbl in ("meter_readings", "clean_load", "weather"):
                    silver_total += cnt

            q_cnt = int(conn.execute(text("SELECT COUNT(*) FROM public.quarantine_rows")).scalar() or 0)
            MEDALLION_ROWS.labels(layer="quarantine", table="quarantine_rows").set(q_cnt)

            q_breakdown = conn.execute(
                text(
                    "SELECT COALESCE(source_file, 'unknown'), reason, COUNT(*) "
                    "FROM public.quarantine_rows GROUP BY source_file, reason"
                )
            ).fetchall()
            for src, reason, cnt in q_breakdown:
                QUARANTINE_ROWS_TOTAL.labels(source_file=str(src), reason=str(reason)).set(int(cnt))

            try:
                b_cnt = int(conn.execute(text("SELECT COUNT(*) FROM bronze.blob_manifest")).scalar() or 0)
                MEDALLION_ROWS.labels(layer="bronze", table="blob_manifest").set(b_cnt)
                b_statuses = conn.execute(
                    text("SELECT status, COUNT(*) FROM bronze.blob_manifest GROUP BY status")
                ).fetchall()
                for b_status, cnt in b_statuses:
                    BRONZE_BLOBS_TOTAL.labels(status=str(b_status)).set(int(cnt))
            except Exception:
                pass

            denom = silver_total + q_cnt
            QUARANTINE_RATIO.set((q_cnt / denom) if denom > 0 else 0.0)
    except Exception:
        pg_ok = False
    DEPENDENCY_UP.labels(dependency="postgres").set(1 if pg_ok else 0)

    try:
        az_ok, _ = check_azurite_fn(azurite_conn_str, timeout=1.5)
    except Exception:
        az_ok = False
    DEPENDENCY_UP.labels(dependency="azurite").set(1 if az_ok else 0)

    mlflow_ok = False
    try:
        resp = httpx.get(f"{mlflow_uri}/health", timeout=1.5)
        mlflow_ok = resp.status_code == 200
    except Exception:
        mlflow_ok = False
    DEPENDENCY_UP.labels(dependency="mlflow").set(1 if mlflow_ok else 0)
