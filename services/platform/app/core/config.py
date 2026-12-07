from pydantic_settings import BaseSettings
 
class Settings(BaseSettings):
    database_url: str = "postgresql://gridsense:gridsense_local_pw@localhost:5432/gridsense"
    jwt_secret: str = "dev_super_secret_key_change_in_prod_32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480
    mlflow_tracking_uri: str = "http://mlflow:5000"
 
settings = Settings()