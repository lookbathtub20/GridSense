from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        protected_namespaces=("settings_",),
    )

    service_name: str = "agent"
    service_version: str = "1.0.0"
    model_version: str = "triage-workflow-v1"
    database_url: str = "postgresql://gridsense:gridsense_local_pw@localhost:5432/gridsense"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"

    forecast_api_url: str = "http://forecast-api:8000"
    anomaly_api_url: str = "http://anomaly-api:8000"
    knowledge_api_url: str = "http://knowledge-api:8000"

    # Strict peer HTTP timeout (<= 3.0s enforced)
    peer_timeout_seconds: float = Field(default=2.5, gt=0.1, le=3.0)
    max_tool_calls: int = Field(default=6, ge=1, le=12)
    llm_api_key: str = ""


settings = Settings()
