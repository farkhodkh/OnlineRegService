# Шаг 2. Инфраструктура в Docker и каркас приложения (≈30 мин, главы 02, 05)

## Что сделать

Поднять одной командой пять сервисов и написать базовые модули приложения: настройки, подключение
к базе и Redis, классы ошибок.

| Сервис | Назначение |
|---|---|
| `postgres` | основная база `booking` и тестовая `booking_test` |
| `redis` | коды подтверждения и брокер Celery |
| `api` | FastAPI; при старте применяет миграции |
| `worker` | Celery worker + beat (периодические задачи) |
| `webhook-mock` | имитация внешней системы |

Все сервисы приложения собираются из одного `Dockerfile` и отличаются только командой запуска.

## Файлы инфраструктуры

#### `Dockerfile`

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
```

#### `docker-compose.yml`

```yaml
x-app-env: &app-env
  DATABASE_URL: postgresql+asyncpg://app:app@postgres:5432/booking
  REDIS_URL: redis://redis:6379/0
  JWT_SECRET: ${JWT_SECRET:-change-me-in-production-at-least-32-bytes}
  OTP_TEST_MODE: "true"
  PUBLIC_BASE_URL: ${PUBLIC_BASE_URL:-http://localhost:8000}
  WEBHOOK_URL: ${WEBHOOK_URL:-http://webhook-mock:9000/webhook}
  WEBHOOK_SECRET: ${WEBHOOK_SECRET:-webhook-secret}

services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: app
      POSTGRES_PASSWORD: app
      POSTGRES_DB: booking
    ports: ["5432:5432"]
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./docker/postgres-init.sql:/docker-entrypoint-initdb.d/init.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U app -d booking"]
      interval: 3s
      timeout: 3s
      retries: 20

  redis:
    image: redis:7-alpine
    ports: ["6379:6379"]
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 3s
      timeout: 3s
      retries: 20

  api:
    build: .
    environment: *app-env
    ports: ["8000:8000"]
    depends_on:
      postgres: {condition: service_healthy}
      redis: {condition: service_healthy}

  worker:
    build: .
    command: celery -A app.worker worker --beat --loglevel=info
    environment: *app-env
    depends_on:
      api: {condition: service_started}  # api применяет миграции
      redis: {condition: service_healthy}

  webhook-mock:
    build: .
    command: uvicorn webhook_mock.main:app --host 0.0.0.0 --port 9000
    environment:
      WEBHOOK_SECRET: ${WEBHOOK_SECRET:-webhook-secret}
      MOCK_FAIL_RATE: ${MOCK_FAIL_RATE:-0}
    ports: ["9000:9000"]

volumes:
  pgdata:
```

Общие переменные окружения вынесены в якорь `x-app-env`, чтобы не повторять их в трёх сервисах.
Healthcheck и `depends_on: condition: service_healthy` гарантируют, что API стартует только после
готовности базы.

#### `docker/postgres-init.sql`

```sql
-- Выполняется один раз при первом запуске контейнера: отдельная база для тестов.
CREATE DATABASE booking_test OWNER app;
```

#### `.env.example`

```bash
# Скопируйте в .env и при необходимости поменяйте значения.
DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/booking
REDIS_URL=redis://localhost:6379/0
JWT_SECRET=change-me-in-production-at-least-32-bytes
OTP_TEST_MODE=true
COOKIE_SECURE=false
PUBLIC_BASE_URL=http://localhost:8000
WEBHOOK_URL=http://localhost:9000/webhook
WEBHOOK_SECRET=webhook-secret
```

## Каркас приложения

Настройки читаются из переменных окружения через `pydantic-settings`: одна и та же сборка работает
локально, в Docker и в тестах.

#### `app/config.py`

```python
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
```

#### `app/db.py`

```python
"""Подключение к PostgreSQL через асинхронный SQLAlchemy."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """Зависимость FastAPI: одна сессия на запрос."""
    async with SessionLocal() as session:
        yield session
```

#### `app/redis_client.py`

```python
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
```

Ошибки предметной области не знают про HTTP: сервисы бросают `Conflict` или `NotFound`, а обработчик
в `main.py` ([глава 10](10-ui.md)) превращает их в ответы 409 и 404.

#### `app/errors.py`

```python
"""Ошибки предметной области. Обработчик в main.py превращает их в HTTP-ответы."""


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFound(DomainError):
    status_code = 404


class Conflict(DomainError):
    status_code = 409


class InvalidRequest(DomainError):
    status_code = 422
```

## Минимальный `main.py` для проверки шага

Полная версия — в [главе 10](10-ui.md). Пока достаточно такой:

```python
from fastapi import FastAPI

app = FastAPI(title="Онлайн-запись")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
```

## Как проверить

```bash
docker compose up -d --build
curl localhost:8000/health        # {"status":"ok"}
docker compose ps                 # все сервисы running, postgres и redis — healthy
```

Пока нет `alembic.ini` и `app/worker.py`, сервисы `api` и `worker` могут не стартовать. Для проверки
этого шага запустите только `docker compose up -d postgres redis` и приложение локально:
`uvicorn app.main:app --reload`.

**Готово, когда** `docker compose up` поднимает всё и `GET /health` отвечает 200.

← [Шаг 1](01-setup.md) · [Шаг 3 →](03-data-model.md)
