import pandas as pd
from sqlalchemy import create_engine, text


def _frame(df: pd.DataFrame, ts_col: str) -> pd.DataFrame:
    df[ts_col] = pd.to_datetime(df[ts_col], utc=True)
    return df.set_index(ts_col).sort_index()


class DataRepo:
    """All SQL lives here. Reads clean_load / weather / feeders / forecasts, writes forecasts only."""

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
        df = self._q("SELECT zone FROM feeders WHERE feeder_id = :f", f=feeder_id)
        return None if df.empty else str(df.iloc[0, 0])

    def latest_load_ts(self, feeder_id: str) -> pd.Timestamp | None:
        df = self._q("SELECT max(ts_start) AS ts FROM clean_load WHERE feeder_id = :f AND load_kw IS NOT NULL",
                     f=feeder_id)
        v = df.iloc[0, 0]
        return None if pd.isna(v) else pd.Timestamp(v).tz_convert("UTC")

    def latest_weather_ts(self, zone: str) -> pd.Timestamp | None:
        df = self._q("SELECT max(ts_start) AS ts FROM weather WHERE zone = :z AND temp_c IS NOT NULL", z=zone)
        v = df.iloc[0, 0]
        return None if pd.isna(v) else pd.Timestamp(v).tz_convert("UTC")

    def latest_forecast_ts(self, feeder_id: str, model_version: str) -> pd.Timestamp | None:
        df = self._q(
            "SELECT max(target_ts) AS ts FROM forecasts WHERE feeder_id = :f AND model_version = :v",
            f=feeder_id, v=model_version,
        )
        v = df.iloc[0, 0]
        return None if pd.isna(v) else pd.Timestamp(v).tz_convert("UTC")

    def load_series(self, feeder_id: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self._q("""SELECT ts_start, load_kw, is_estimated FROM clean_load
                        WHERE feeder_id = :f AND ts_start >= :s AND ts_start <= :e""",
                     f=feeder_id, s=start.to_pydatetime(), e=end.to_pydatetime())
        return _frame(df, "ts_start")

    def weather(self, zone: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        df = self._q("""SELECT ts_start, temp_c, humidity_pct FROM weather
                        WHERE zone = :z AND ts_start >= :s AND ts_start <= :e""",
                     z=zone, s=start.to_pydatetime(), e=end.to_pydatetime())
        return _frame(df, "ts_start")

    def read_forecast(self, feeder_id: str, start: pd.Timestamp, end: pd.Timestamp, model_version: str) -> pd.DataFrame:
        df = self._q("""SELECT target_ts, predicted_kw FROM forecasts
                        WHERE feeder_id = :f AND model_version = :v AND target_ts >= :s AND target_ts <= :e""",
                     f=feeder_id, v=model_version, s=start.to_pydatetime(), e=end.to_pydatetime())
        return _frame(df, "target_ts")

    def upsert_forecasts(self, rows: list[dict]) -> int:
        """Idempotent: the same (feeder, target_ts, model_version) never creates a second row."""
        if not rows:
            return 0
        sql = text("""INSERT INTO forecasts (feeder_id, target_ts, predicted_kw, model_version)
                      VALUES (:feeder_id, :target_ts, :predicted_kw, :model_version)
                      ON CONFLICT (feeder_id, target_ts, model_version)
                      DO UPDATE SET predicted_kw = EXCLUDED.predicted_kw, created_at = now()""")
        with self.engine.begin() as conn:
            conn.execute(sql, rows)
        return len(rows)
