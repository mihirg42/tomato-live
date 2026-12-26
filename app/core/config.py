from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Tomato Live API"

    database_url: str
    redis_url: str

    @field_validator("database_url", mode="before")
    @classmethod
    def use_psycopg(cls, value: str) -> str:
        # Hosted Postgres commonly supplies a plain postgresql:// URL.
        for prefix in ("postgresql://", "postgres://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix):]
        return value

    jwt_secret: SecretStr = Field(min_length=32)
    jwt_expire_minutes: int = Field(default=120, gt=0)

    enable_eval_endpoints: bool = False
    dispatch_radius_km: float = Field(default=5.0, gt=0, le=100)
    celery_broker_url: str = "redis://localhost:6379/2"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )
    payment_webhook_secret: SecretStr | None = None

    payment_timestamp_tolerance_seconds: int = Field(
        default=300,
        gt=0,
    )

    llm_api_key: SecretStr | None = None

    llm_model: str = "gemini-3.1-flash-lite"

    llm_timeout_seconds: float = Field(
        default=15.0,
        gt=0,
        le=60,
    )


settings = Settings()
