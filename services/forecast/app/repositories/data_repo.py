import pandas as pd
from sqlalchemy import create_engine, text


def _frame(df: pd.DataFrame, ts_col: str) -> pd.DataFrame:
    df[ts_col] = pd.to_datetime(df[ts_col], utc=True)
    return df.set_index(ts_col).sort_index()


class DataRepo:
    """PostgreSQL repository reading Silver/Gold tables and upserting forecasts & errors."""

    def __init__(self, database_url: str):
        self.engine = create_engine(database_url, pool_pre_ping=True, pool_size=5)

    def _q(self, sql: str, **params) -> pd.DataFrame:
        with self.engine.connect() as conn:
            return pd.read_sql(text(sql), conn, params=params)

    def ping(self) -> bool:
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True

    def feeder_zone(self, feeder_id: str) -> str | None:
        df = self._q("SELECT zone FROM public.feeders WHERE feeder_id = :f", f=feeder_id)
        return None if df.empty else str(df.iloc[0, 0])

    def latest_load_ts(self, feeder_id: str) -> pd.Timestamp | None:
        df = self._q(
            """SELECT max(ts_start) AS ts FROM public.clean_load
               WHERE feeder_id = :f AND load_kw IS NOT NULL
                 AND ts_start < CAST('2024-10-01T00:00:00Z' AS TIMESTAMPTZ)""",
            f=feeder_id,
        )
        v = df.iloc[0, 0]
        return None if pd.isna(v) else pd.Timestamp(v).tz_convert("UTC")

    def load_series(self, feeder_id: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self._q(
            """SELECT ts_start, load_kw, is_estimated FROM public.clean_load
               WHERE feeder_id = :f AND ts_start >= :s AND ts_start <= :e""",
            f=feeder_id,
            s=start.to_pydatetime(),
            e=end.to_pydatetime(),
        )
        return _frame(df, "ts_start")

    def weather(self, zone: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self._q(
            """SELECT ts_start, temp_c, humidity_pct FROM public.weather
               WHERE zone = :z AND ts_start >= :s AND ts_start <= :e""",
            z=zone,
            s=start.to_pydatetime(),
            e=end.to_pydatetime(),
        )
        return _frame(df, "ts_start")

    def read_forecast(self, feeder_id: str, start: pd.Timestamp, end: pd.Timestamp, model_version: str) -> pd.DataFrame:
        df = self._q(
            """SELECT target_ts, predicted_kw FROM public.forecasts
               WHERE feeder_id = :f AND model_version = :v AND target_ts >= :s AND target_ts <= :e""",
            f=feeder_id,
            v=model_version,
            s=start.to_pydatetime(),
            e=end.to_pydatetime(),
        )
        return _frame(df, "target_ts")

    def upsert_forecasts(self, rows: list[dict]) -> int:
        """Idempotent: same (feeder_id, target_ts, model_version) updates predicted_kw."""
        if not rows:
            return 0
        sql = text(
            """
            INSERT INTO public.forecasts (feeder_id, target_ts, predicted_kw, model_version)
            VALUES (:feeder_id, :target_ts, :predicted_kw, :model_version)
            ON CONFLICT (feeder_id, target_ts, model_version)
            DO UPDATE SET predicted_kw = EXCLUDED.predicted_kw, created_at = now()
            """
        )
        with self.engine.begin() as conn:
            conn.execute(sql, rows)
        return len(rows)

    def upsert_forecast_errors(self, rows: list[dict]) -> int:
        """Idempotent: same (feeder_id, day, model_version) updates daily wape and rmse."""
        if not rows:
            return 0
        sql = text(
            """
            INSERT INTO public.forecast_errors (feeder_id, day, wape, rmse, model_version)
            VALUES (:feeder_id, :day, :wape, :rmse, :model_version)
            ON CONFLICT (feeder_id, day, model_version)
            DO UPDATE SET wape = EXCLUDED.wape, rmse = EXCLUDED.rmse
            """
        )
        with self.engine.begin() as conn:
            conn.execute(sql, rows)
        return len(rows)

    def read_latest_wape(self) -> list[tuple[str, str, float]]:
        df = self._q(
            """
            SELECT DISTINCT ON (feeder_id, model_version) feeder_id, model_version, wape
            FROM public.forecast_errors
            WHERE wape IS NOT NULL
            ORDER BY feeder_id, model_version, day DESC
            """
        )
        return [(str(r.feeder_id), str(r.model_version), float(r.wape)) for r in df.itertuples()]
