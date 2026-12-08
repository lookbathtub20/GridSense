from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "forecast"
    service_version: str = "1.0.0"
    database_url: str = "postgresql://gridsense:gridsense_local_pw@localhost:5432/gridsense"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"
    jwt_role_claim: str = "role"
    artifact_dir: str = "/models/forecast/champion"
    mlflow_tracking_uri: str = "http://mlflow:5000"
    mlflow_model_name: str = "forecast"
    mlflow_model_alias: str = "champion"
    holidays_csv: str = "app/resources/holidays.csv"
    max_history_gap_hours: int = 3
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
