"""Общий асинхронный клиент Redis."""

from redis.asyncio import Redis

from app.config import settings

_redis: Redis | None = None


def get_redis() -> Redis:
    """Зависимость FastAPI. Клиент создаётся при первом обращении."""
    global _redis
    if _redis is None:
        _redis = Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis
