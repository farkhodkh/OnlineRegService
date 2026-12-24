import os

# Тесты работают с отдельной базой и отдельной БД Redis. Задаём до импорта приложения.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5432/booking_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ["OTP_TEST_MODE"] = "true"

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.redis_client import get_redis  # noqa: E402
from app.services import webhooks  # noqa: E402
from tests.helpers import EVERY_DAY_9_TO_18, login  # noqa: E402


@pytest_asyncio.fixture
async def engine():
    # NullPool: у каждого запроса своё соединение, как у отдельных клиентов.
    # Это нужно для честной проверки гонок.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def redis_client():
    client = Redis.from_url(settings.redis_url, decode_responses=True)
    await client.flushdb()
    yield client
    await client.aclose()


@pytest.fixture
def enqueued(monkeypatch) -> list:
    """Вместо Celery складываем id событий в список."""
    calls: list = []

    async def fake_enqueue(event_id):
        calls.append(event_id)

    monkeypatch.setattr(webhooks, "enqueue_delivery", fake_enqueue)
    return calls


@pytest_asyncio.fixture
async def make_client(engine, redis_client, enqueued):
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_redis] = lambda: redis_client
    clients: list[AsyncClient] = []

    async def factory(phone: str | None = None, **names: str) -> AsyncClient:
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        if phone:
            await login(client, phone, **names)
        return client

    yield factory
    for client in clients:
        await client.aclose()
    app.dependency_overrides.clear()


@pytest.fixture
def make_admin(make_client):
    async def factory(
        phone: str = "+79991110000",
        fmt: str = "individual",
        capacity: int = 1,
        hours: list[dict] = EVERY_DAY_9_TO_18,
    ) -> tuple[AsyncClient, str]:
        client = await make_client(phone)
        response = await client.post(
            "/api/admin/register",
            json={"first_name": "Анна", "last_name": "Смирнова", "business_name": "Студия"},
        )
        assert response.status_code == 201, response.text
        response = await client.put(
            "/api/admin/schedule",
            json={
                "timezone": "Europe/Moscow",
                "format": fmt,
                "capacity": capacity,
                "working_hours": hours,
            },
        )
        assert response.status_code == 200, response.text
        return client, response.json()["slug"]

    return factory


@pytest.fixture
def make_customer(make_client):
    async def factory(
        phone: str, first_name: str = "Иван", last_name: str = "Петров"
    ) -> AsyncClient:
        return await make_client(phone, first_name=first_name, last_name=last_name)

    return factory
