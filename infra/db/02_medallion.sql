-- GridSense Medallion Architecture Extensions (Bronze & Gold layers)
-- Canonical Silver tables live in `public` (defined in contracts/tables.sql) and are NEVER altered.

CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS gold;

-- Bronze: SHA-256 deduplicated raw blob manifest landed in Azurite container `gridsense-bronze`
CREATE TABLE IF NOT EXISTS bronze.blob_manifest (
    blob_path        TEXT PRIMARY KEY,
    sha256_hash      TEXT NOT NULL UNIQUE,
    dataset          TEXT NOT NULL DEFAULT 'unknown',
    file_size_bytes  BIGINT NOT NULL DEFAULT 0,
    uploaded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    processed_at     TIMESTAMPTZ,
    status           TEXT NOT NULL DEFAULT 'landed'
                     CHECK (status IN ('landed', 'processing', 'processed', 'duplicate_skipped', 'failed')),
    rows_in          BIGINT NOT NULL DEFAULT 0,
    rows_quarantined BIGINT NOT NULL DEFAULT 0
);

-- Bronze: Ingestion pipeline execution history for idempotency & observability
CREATE TABLE IF NOT EXISTS bronze.pipeline_runs (
    run_id           TEXT PRIMARY KEY,
    pipeline_name    TEXT NOT NULL DEFAULT 'medallion-ingest',
    status           TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed', 'skipped')),
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    rows_in          BIGINT NOT NULL DEFAULT 0,
    rows_quarantined BIGINT NOT NULL DEFAULT 0,
    detail           JSONB
);

-- Helpful read indexes on Silver tables (non-breaking)
CREATE INDEX IF NOT EXISTS idx_meter_readings_ts_start ON public.meter_readings (ts_start);
CREATE INDEX IF NOT EXISTS idx_clean_load_ts_start ON public.clean_load (ts_start);
CREATE INDEX IF NOT EXISTS idx_quarantine_rows_ingested_at ON public.quarantine_rows (ingested_at);
CREATE INDEX IF NOT EXISTS idx_quarantine_rows_source_reason ON public.quarantine_rows (source_file, reason);

-- Gold: Materialized/refreshed per-meter behavioral features feeding Anomaly service
CREATE TABLE IF NOT EXISTS gold.meter_features (
    meter_id         TEXT PRIMARY KEY REFERENCES public.meters(meter_id),
    feeder_id        TEXT NOT NULL,
    category         TEXT NOT NULL,
    sanctioned_kw    DOUBLE PRECISION,
    reading_hours    INTEGER NOT NULL DEFAULT 0,
    mean_kwh         DOUBLE PRECISION,
    max_kwh          DOUBLE PRECISION,
    load_factor      DOUBLE PRECISION,
    night_day_ratio  DOUBLE PRECISION,
    zero_pct         DOUBLE PRECISION,
    peer_z           DOUBLE PRECISION,
    refreshed_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION gold.refresh_meter_features() RETURNS VOID AS $$
BEGIN
    INSERT INTO gold.meter_features (
        meter_id, feeder_id, category, sanctioned_kw,
        reading_hours, mean_kwh, max_kwh, load_factor,
        night_day_ratio, zero_pct, peer_z, refreshed_at
    )
    WITH per_meter AS (
        SELECT
            mr.meter_id,
            m.feeder_id,
            m.category,
            m.sanctioned_kw,
            COUNT(*)::INTEGER AS reading_hours,
            AVG(mr.kwh) AS mean_kwh,
            MAX(mr.kwh) AS max_kwh,
            AVG(mr.kwh) / NULLIF(m.sanctioned_kw, 0) AS load_factor,
            AVG(CASE WHEN EXTRACT(HOUR FROM mr.ts_start AT TIME ZONE 'Asia/Kolkata') IN (22, 23, 0, 1, 2, 3, 4, 5) THEN mr.kwh END)
                / NULLIF(AVG(CASE WHEN EXTRACT(HOUR FROM mr.ts_start AT TIME ZONE 'Asia/Kolkata') BETWEEN 6 AND 21 THEN mr.kwh END), 0)
                AS night_day_ratio,
            AVG(CASE WHEN mr.kwh = 0 THEN 1.0 ELSE 0.0 END) * 100.0 AS zero_pct
        FROM public.meter_readings mr
        JOIN public.meters m ON m.meter_id = mr.meter_id
        GROUP BY mr.meter_id, m.feeder_id, m.category, m.sanctioned_kw
    ),
    cat_stats AS (
        SELECT
            category,
            AVG(mean_kwh) AS cat_mean_kwh,
            STDDEV_POP(mean_kwh) AS cat_std_kwh
        FROM per_meter
        GROUP BY category
    )
    SELECT
        pm.meter_id,
        pm.feeder_id,
        pm.category,
        pm.sanctioned_kw,
        pm.reading_hours,
        pm.mean_kwh,
        pm.max_kwh,
        pm.load_factor,
        COALESCE(pm.night_day_ratio, 0.0) AS night_day_ratio,
        pm.zero_pct,
        COALESCE((pm.mean_kwh - cs.cat_mean_kwh) / NULLIF(cs.cat_std_kwh, 0), 0.0) AS peer_z,
        now() AS refreshed_at
    FROM per_meter pm
    JOIN cat_stats cs ON cs.category = pm.category
    ON CONFLICT (meter_id) DO UPDATE SET
        feeder_id = EXCLUDED.feeder_id,
        category = EXCLUDED.category,
        sanctioned_kw = EXCLUDED.sanctioned_kw,
        reading_hours = EXCLUDED.reading_hours,
        mean_kwh = EXCLUDED.mean_kwh,
        max_kwh = EXCLUDED.max_kwh,
        load_factor = EXCLUDED.load_factor,
        night_day_ratio = EXCLUDED.night_day_ratio,
        zero_pct = EXCLUDED.zero_pct,
        peer_z = EXCLUDED.peer_z,
        refreshed_at = EXCLUDED.refreshed_at;
END;
$$ LANGUAGE plpgsql;

-- Gold: Joined clean_load + weather + IST cyclical calendar features feeding Forecasting service
CREATE OR REPLACE VIEW gold.feeder_hourly_features AS
SELECT
    cl.feeder_id,
    f.zone,
    f.area_type,
    f.rated_kw,
    cl.ts_start,
    (cl.ts_start AT TIME ZONE 'Asia/Kolkata') AS ts_ist,
    cl.load_kw,
    cl.is_estimated,
    CASE
        WHEN f.rated_kw IS NOT NULL AND f.rated_kw > 0 THEN cl.load_kw / f.rated_kw
        ELSE NULL
    END AS load_factor,
    w.temp_c,
    w.humidity_pct,
    EXTRACT(HOUR FROM cl.ts_start AT TIME ZONE 'UTC')::INTEGER AS hour_utc,
    EXTRACT(DOW FROM cl.ts_start AT TIME ZONE 'UTC')::INTEGER AS day_of_week_utc,
    EXTRACT(HOUR FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata')::INTEGER AS ist_hour,
    EXTRACT(DOW FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata')::INTEGER AS ist_dow,
    SIN(2 * PI() * EXTRACT(HOUR FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata') / 24.0) AS hour_sin,
    COS(2 * PI() * EXTRACT(HOUR FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata') / 24.0) AS hour_cos,
    SIN(2 * PI() * EXTRACT(DOW FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata') / 7.0) AS dow_sin,
    COS(2 * PI() * EXTRACT(DOW FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata') / 7.0) AS dow_cos,
    (EXTRACT(DOW FROM cl.ts_start AT TIME ZONE 'Asia/Kolkata') IN (0, 6)) AS is_weekend
FROM public.clean_load cl
JOIN public.feeders f ON f.feeder_id = cl.feeder_id
LEFT JOIN public.weather w ON w.zone = f.zone AND w.ts_start = cl.ts_start;

-- Gold: Executive KPIs powering Operator Home & Grafana dashboards
CREATE OR REPLACE VIEW gold.executive_kpis AS
WITH silver_counts AS (
    SELECT
        (SELECT COUNT(*) FROM public.feeders) AS total_feeders,
        (SELECT COUNT(*) FROM public.meters) AS total_meters,
        (SELECT COUNT(*) FROM public.meter_readings) AS meter_reading_rows,
        (SELECT COUNT(*) FROM public.clean_load) AS clean_load_rows,
        (SELECT COUNT(*) FROM public.weather) AS weather_rows,
        (SELECT COUNT(*) FROM public.quarantine_rows) AS quarantined_rows,
        (SELECT COALESCE(MAX(load_kw), 0.0) FROM public.clean_load) AS peak_feeder_load_kw,
        (SELECT COUNT(*) FROM public.outage_events WHERE end_ts IS NULL) AS open_outages,
        (SELECT COUNT(*) FROM public.crews WHERE lower(status) = 'available') AS available_crews,
        (SELECT COUNT(*) FROM public.crews) AS total_crews,
        (SELECT COUNT(*) FROM public.agent_runs WHERE status = 'pending_approval') AS pending_approvals
)
SELECT
    total_feeders,
    total_meters,
    (meter_reading_rows + clean_load_rows + weather_rows) AS total_silver_rows,
    quarantined_rows,
    CASE
        WHEN (meter_reading_rows + clean_load_rows + weather_rows + quarantined_rows) > 0
        THEN (quarantined_rows::DOUBLE PRECISION / (meter_reading_rows + clean_load_rows + weather_rows + quarantined_rows)) * 100.0
        ELSE 0.0
    END AS quarantine_rate_pct,
    peak_feeder_load_kw,
    open_outages,
    available_crews,
    total_crews,
    pending_approvals
FROM silver_counts;

-- Gold: Data quality quarantine summary by source file & reason
CREATE OR REPLACE VIEW gold.platform_data_quality_summary AS
SELECT
    source_file,
    reason,
    COUNT(*) AS quarantined_count,
    MIN(ingested_at) AS first_seen_at,
    MAX(ingested_at) AS last_seen_at
FROM public.quarantine_rows
GROUP BY source_file, reason;
