from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://postgres:postgres@db:5432/gridsense"
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_role_claim: str = "role"          # must match the claim the Platform's tokens use
    artifact_dir: str = "/models/forecast/champion"
    mlflow_tracking_uri: str = ""
    mlflow_model_name: str = "forecast"
    mlflow_model_alias: str = "champion"
    holidays_csv: str = "app/resources/holidays.csv"
    max_history_gap_hours: int = 3
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
