from pathlib import Path
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    service_name: str = "anomaly"
    service_version: str = "1.0.0"
    model_version: str = "anomaly-blend-v2"
    database_url: str = "postgresql://gridsense:gridsense_local_pw@localhost:5432/gridsense"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    mlflow_tracking_uri: str = "http://mlflow:5000"
    anomaly_model_dir: str = str(Path(__file__).resolve().parents[2] / "models" / "anomaly")


settings = Settings()
