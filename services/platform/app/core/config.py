from pydantic_settings import BaseSettings


DEFAULT_AZURITE_CONN_STR = (
    "DefaultEndpointsProtocol=http;"
    "AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
    "BlobEndpoint=http://localhost:10000/devstoreaccount1;"
)


class Settings(BaseSettings):
    service_name: str = "platform"
    service_version: str = "1.0.0"
    database_url: str = "postgresql://gridsense:gridsense_local_pw@localhost:5432/gridsense"
    azurite_connection_string: str = DEFAULT_AZURITE_CONN_STR
    azurite_container: str = "gridsense-bronze"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    mlflow_tracking_uri: str = "http://mlflow:5000"


settings = Settings()
