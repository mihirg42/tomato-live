from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Tomato Live API"

    database_url: str
    redis_url: str

    jwt_secret: SecretStr = Field(min_length=32)
    jwt_expire_minutes: int = Field(default=120, gt=0)

    enable_eval_endpoints: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
