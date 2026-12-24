"""Одноразовые коды подтверждения телефона. Кладем в Redis на 5 минут."""

import logging
import secrets
from typing import Protocol

from redis.asyncio import Redis

from app.config import settings

logger = logging.getLogger(__name__)

# Из доку, код админа по умолчанию
TEST_CODE = "0000"


class TooManyAttempts(Exception):
    pass


class OtpSender(Protocol):
    async def send(self, phone: str, code: str) -> None: ...


class LogOtpSender:
    """Тестовый отправитель: вместо SMS пишет код в лог. Реальный провайдер подключается здесь."""

    async def send(self, phone: str, code: str) -> None:
        logger.info("Код подтверждения для %s: %s", phone, code)


class OtpService:
    def __init__(self, redis: Redis, sender: OtpSender | None = None) -> None:
        self.redis = redis
        self.sender = sender or LogOtpSender()

    @staticmethod
    def _keys(phone: str) -> tuple[str, str]:
        return f"otp:code:{phone}", f"otp:attempts:{phone}"

    @staticmethod
    def _generate() -> str:
        if settings.otp_test_mode:
            return TEST_CODE
        return f"{secrets.randbelow(10_000):04d}"

    async def request_code(self, phone: str) -> None:
        code_key, attempts_key = self._keys(phone)
        code = self._generate()
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(code_key, code, ex=settings.otp_ttl_seconds)
            pipe.delete(attempts_key)
            await pipe.execute()
        await self.sender.send(phone, code)

    async def verify(self, phone: str, code: str) -> bool:
        code_key, attempts_key = self._keys(phone)
        attempts = await self.redis.incr(attempts_key)
        if attempts == 1:
            await self.redis.expire(attempts_key, settings.otp_ttl_seconds)
        if attempts > settings.otp_max_attempts:
            raise TooManyAttempts
        stored = await self.redis.get(code_key)
        if stored is None or not secrets.compare_digest(stored, code):
            return False
        await self.redis.delete(code_key, attempts_key)  # код одноразовый
        return True