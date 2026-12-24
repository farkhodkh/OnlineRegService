"""Настройки приложения. Значения берутся из переменных окружения и файла .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://app:app@localhost:5432/booking"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: str = "change-me-in-production-at-least-32-bytes"
    jwt_ttl_hours: int = 24 * 7
    cookie_secure: bool = False  # true, когда сервис работает по HTTPS

    otp_test_mode: bool = True  # код подтверждения всегда 0000
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5

    public_base_url: str = "http://localhost:8000"
    booking_horizon_days: int = 30  # на сколько дней вперёд открыта запись

    webhook_url: str = "http://localhost:9000/webhook"
    webhook_secret: str = "webhook-secret"
    webhook_timeout_seconds: float = 5.0


settings = Settings()
