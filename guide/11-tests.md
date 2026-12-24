# Шаг 11. Тесты (≈1,5 ч, главы 01, 04)

## Подход

- `pytest-asyncio` в режиме `auto` и `httpx.AsyncClient` с `ASGITransport`: запросы идут в приложение
  напрямую, без запуска сервера.
- Настоящие PostgreSQL и Redis из `docker compose` (база `booking_test`, Redis БД 15). Гонки, частичные
  индексы и `ON CONFLICT` на SQLite проверить нельзя.
- Перед каждым тестом схема пересоздаётся.
- Движок с `NullPool`: у каждого запроса своё соединение, как у отдельных клиентов. Иначе тест на гонку
  ничего бы не проверял.
- Celery подменяется: `enqueue_delivery` просто складывает id событий в список. Саму доставку тестирует
  `test_webhooks.py` через `httpx.MockTransport`.

## Запуск

```bash
docker compose up -d postgres redis
pytest
```

## Файлы

#### `tests/conftest.py`

```python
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
```

#### `tests/helpers.py`

```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from httpx import AsyncClient

MOSCOW = ZoneInfo("Europe/Moscow")
EVERY_DAY_9_TO_18 = [{"weekday": d, "start": "09:00", "end": "18:00"} for d in range(7)]


def tomorrow_at(hour: int) -> str:
    """Начало слота завтра в указанный час по Москве, в ISO 8601 с поясом."""
    day = datetime.now(MOSCOW).date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour, tzinfo=MOSCOW).isoformat()


async def login(client: AsyncClient, phone: str, **names: str) -> dict:
    response = await client.post("/api/auth/code", json={"phone": phone})
    assert response.status_code == 204, response.text
    response = await client.post("/api/auth/verify", json={"phone": phone, "code": "0000", **names})
    assert response.status_code == 200, response.text
    data = response.json()
    client.headers["Authorization"] = f"Bearer {data['access_token']}"
    return data["user"]
```

#### `tests/test_auth.py`

```python
async def test_wrong_code_is_rejected(make_client):
    client = await make_client()
    await client.post("/api/auth/code", json={"phone": "+79991230001"})
    response = await client.post("/api/auth/verify", json={"phone": "+79991230001", "code": "1234"})
    assert response.status_code == 400


async def test_phone_formats_resolve_to_same_user(make_client):
    client = await make_client()
    users = []
    for phone in ["8 (999) 123-00-01", "+7 999 123 00 01"]:
        await client.post("/api/auth/code", json={"phone": phone})
        response = await client.post("/api/auth/verify", json={"phone": phone, "code": "0000"})
        assert response.status_code == 200, response.text
        users.append(response.json()["user"])
    assert users[0]["id"] == users[1]["id"]
    assert users[0]["phone"] == "+79991230001"


async def test_invalid_phone_is_rejected(make_client):
    client = await make_client()
    response = await client.post("/api/auth/code", json={"phone": "12345"})
    assert response.status_code == 422


async def test_too_many_attempts(make_client):
    client = await make_client()
    await client.post("/api/auth/code", json={"phone": "+79991230002"})
    for _ in range(5):
        await client.post("/api/auth/verify", json={"phone": "+79991230002", "code": "9999"})
    response = await client.post("/api/auth/verify", json={"phone": "+79991230002", "code": "0000"})
    assert response.status_code == 429


async def test_protected_endpoint_requires_login(make_client):
    client = await make_client()
    response = await client.get("/api/me/bookings")
    assert response.status_code == 401
```

#### `tests/test_schedule.py`

```python
from datetime import datetime, timedelta

from tests.helpers import EVERY_DAY_9_TO_18, MOSCOW


async def test_register_and_get_link(make_admin):
    client, slug = await make_admin()
    response = await client.get("/api/admin/schedule")
    data = response.json()
    assert data["link"].endswith(f"/b/{slug}")
    assert data["is_configured"] is True
    assert len(data["working_hours"]) == 7


async def test_register_twice_conflicts(make_admin):
    client, _ = await make_admin()
    response = await client.post(
        "/api/admin/register", json={"first_name": "Анна", "last_name": "Смирнова"}
    )
    assert response.status_code == 409


async def test_schedule_can_be_replaced(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={
            "format": "group",
            "capacity": 4,
            "working_hours": [{"weekday": 0, "start": "10:00", "end": "12:00"}],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["working_hours"] == [
        {"weekday": 0, "start": "10:00:00", "end": "12:00:00"}
    ]


async def test_group_requires_capacity_of_two(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={"format": "group", "capacity": 1, "working_hours": EVERY_DAY_9_TO_18},
    )
    assert response.status_code == 422


async def test_individual_capacity_is_forced_to_one(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={"format": "individual", "capacity": 10, "working_hours": EVERY_DAY_9_TO_18},
    )
    assert response.json()["capacity"] == 1


async def test_non_whole_hours_rejected(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={
            "format": "individual",
            "working_hours": [{"weekday": 0, "start": "09:30", "end": "18:00"}],
        },
    )
    assert response.status_code == 422


async def test_slots_follow_schedule(make_admin, make_client):
    _, slug = await make_admin()
    anonymous = await make_client()
    tomorrow = (datetime.now(MOSCOW) + timedelta(days=1)).date()
    response = await anonymous.get(
        f"/api/public/{slug}/slots", params={"from": str(tomorrow), "to": str(tomorrow)}
    )
    slots = response.json()
    hours = [datetime.fromisoformat(s["starts_at"]).astimezone(MOSCOW).hour for s in slots]
    assert hours == list(range(9, 18))  # 9:00 … 17:00, последний слот заканчивается в 18:00
    assert all(s["free"] == 1 for s in slots)


async def test_slots_never_in_the_past(make_admin, make_client):
    _, slug = await make_admin()
    anonymous = await make_client()
    slots = (await anonymous.get(f"/api/public/{slug}/slots")).json()
    now = datetime.now(MOSCOW)
    assert slots and all(datetime.fromisoformat(s["starts_at"]) > now for s in slots)
```

### Тест на гонку — главный

`test_group_slot_never_overbooked` запускает 10 записей одновременно через `asyncio.gather` в группу
на 3 места и проверяет, что прошло ровно 3. Попробуйте заменить условный `UPDATE` в
[главе 07](07-booking.md) на «прочитать `booked_count` → сравнить в Python → записать»: тест упадёт.

#### `tests/test_booking.py`

```python
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import WebhookEvent
from tests.helpers import login, tomorrow_at


async def test_group_slot_never_overbooked(make_admin, make_client):
    """10 клиентов одновременно записываются в группу на 3 места: проходят ровно 3."""
    _, slug = await make_admin(fmt="group", capacity=3)
    clients = [await make_client() for _ in range(10)]
    for i, client in enumerate(clients):
        await login(client, f"+799922200{i:02d}", first_name="Клиент", last_name=str(i))

    slot = tomorrow_at(10)
    responses = await asyncio.gather(
        *(c.post(f"/api/public/{slug}/bookings", json={"starts_at": slot}) for c in clients)
    )
    codes = [r.status_code for r in responses]
    assert codes.count(201) == 3, codes
    assert codes.count(409) == 7, codes

    slots = (await clients[0].get(f"/api/public/{slug}/slots")).json()
    booked = next(
        s for s in slots if s["starts_at"] == responses[codes.index(201)].json()["starts_at"]
    )
    assert booked["free"] == 0


async def test_individual_slot_allows_one_client(make_admin, make_customer):
    _, slug = await make_admin()
    first = await make_customer("+79993330001")
    second = await make_customer("+79993330002")
    slot = tomorrow_at(11)
    assert (
        await first.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201
    response = await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    assert response.status_code == 409
    assert response.json()["detail"] == "На это время мест нет"


async def test_same_client_cannot_book_twice(make_admin, make_customer):
    _, slug = await make_admin(fmt="group", capacity=5)
    client = await make_customer("+79993330003")
    slot = tomorrow_at(12)
    assert (
        await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201
    response = await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    assert response.status_code == 409
    slots = (await client.get(f"/api/public/{slug}/slots")).json()
    assert any(s["free"] == 4 for s in slots)  # неудачная попытка не заняла место


async def test_time_outside_schedule_rejected(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79993330004")
    for slot in [tomorrow_at(20), tomorrow_at(10).replace(":00:00", ":30:00")]:
        response = await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
        assert response.status_code == 422, slot


async def test_past_time_rejected(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79993330005")
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": "2020-01-06T10:00:00+03:00"}
    )
    assert response.status_code == 422


async def test_booking_requires_name(make_admin, make_client):
    _, slug = await make_admin()
    client = await make_client("+79993330006")  # вошёл без имени и фамилии
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(10)}
    )
    assert response.status_code == 422


async def test_booking_creates_webhook_event(make_admin, make_customer, engine, enqueued):
    admin_client, slug = await make_admin()
    client = await make_customer("+79993330007", first_name="Мария", last_name="Иванова")
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(15)}
    )
    assert response.status_code == 201

    async with async_sessionmaker(engine)() as session:
        events = (await session.scalars(select(WebhookEvent))).all()
    assert len(events) == 1
    event = events[0]
    assert enqueued == [event.id]
    assert event.event_type == "booking.created"
    assert event.payload["client"] == {
        "first_name": "Мария",
        "last_name": "Иванова",
        "phone": "+79993330007",
    }
    assert event.payload["booking"]["id"] == response.json()["id"]

    admin_bookings = (await admin_client.get("/api/admin/bookings")).json()
    assert [b["client_name"] for b in admin_bookings] == ["Мария Иванова"]
```

#### `tests/test_cancel.py`

```python
import asyncio

from tests.helpers import tomorrow_at


async def test_cancel_frees_the_place(make_admin, make_customer):
    _, slug = await make_admin()
    first = await make_customer("+79994440001")
    second = await make_customer("+79994440002")
    slot = tomorrow_at(10)

    booking = (await first.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    assert (
        await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 409

    response = await first.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    assert (
        await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201


async def test_client_can_rebook_after_cancel(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79994440003")
    slot = tomorrow_at(11)
    booking = (await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    await client.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert (
        await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201


async def test_cannot_cancel_foreign_booking(make_admin, make_customer):
    _, slug = await make_admin()
    owner = await make_customer("+79994440004")
    stranger = await make_customer("+79994440005")
    booking = (
        await owner.post(f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(12)})
    ).json()
    response = await stranger.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert response.status_code == 404


async def test_parallel_double_cancel_frees_place_once(make_admin, make_customer):
    _, slug = await make_admin(fmt="group", capacity=2)
    client = await make_customer("+79994440006")
    other = await make_customer("+79994440007")
    slot = tomorrow_at(13)
    booking = (await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    await other.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})

    responses = await asyncio.gather(
        *(client.post(f"/api/me/bookings/{booking['id']}/cancel") for _ in range(5))
    )
    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409, 409]
    slots = (await client.get(f"/api/public/{slug}/slots")).json()
    target = next(s for s in slots if s["starts_at"] == booking["starts_at"])
    assert target["free"] == 1  # освободилось одно место, а не пять


async def test_client_sees_bookings_to_different_admins(make_admin, make_customer):
    _, slug_a = await make_admin(phone="+79995550001")
    _, slug_b = await make_admin(phone="+79995550002")
    client = await make_customer("+79994440008")
    await client.post(f"/api/public/{slug_a}/bookings", json={"starts_at": tomorrow_at(10)})
    await client.post(f"/api/public/{slug_b}/bookings", json={"starts_at": tomorrow_at(14)})

    bookings = (await client.get("/api/me/bookings")).json()
    assert {b["admin_slug"] for b in bookings} == {slug_a, slug_b}
```

#### `tests/test_webhooks.py`

```python
import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import WebhookEvent, WebhookStatus
from app.services.webhooks import encode_payload, sign_payload
from app.worker import WebhookDeliveryError, deliver_event
from webhook_mock.main import app as mock_app


async def _create_event(engine) -> uuid.UUID:
    event_id = uuid.uuid4()
    async with async_sessionmaker(engine)() as session:
        session.add(
            WebhookEvent(
                id=event_id, event_type="booking.created", payload={"event_id": str(event_id)}
            )
        )
        await session.commit()
    return event_id


async def _load(engine, event_id) -> WebhookEvent:
    async with async_sessionmaker(engine)() as session:
        return await session.get(WebhookEvent, event_id)


async def test_delivery_is_signed_and_marked_delivered(engine):
    event_id = await _create_event(engine)
    received: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200)

    status = await deliver_event(
        event_id, final_attempt=False, transport=httpx.MockTransport(handler)
    )
    assert status is WebhookStatus.delivered
    request = received[0]
    assert request.headers["X-Event-Id"] == str(event_id)
    assert request.headers["X-Signature"] == sign_payload(request.content)
    assert json.loads(request.content) == {"event_id": str(event_id)}

    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.delivered and event.attempts == 1

    # Повторный вызов (например, от периодической задачи) ничего не отправляет.
    assert (
        await deliver_event(event_id, final_attempt=False, transport=httpx.MockTransport(handler))
        is None
    )
    assert len(received) == 1


async def test_failed_delivery_stays_pending_until_last_attempt(engine):
    event_id = await _create_event(engine)
    transport = httpx.MockTransport(lambda request: httpx.Response(503))

    with pytest.raises(WebhookDeliveryError):
        await deliver_event(event_id, final_attempt=False, transport=transport)
    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.pending and event.attempts == 1
    assert "503" in event.last_error

    with pytest.raises(WebhookDeliveryError):
        await deliver_event(event_id, final_attempt=True, transport=transport)
    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.failed and event.attempts == 2


async def test_mock_receiver_checks_signature_and_duplicates():
    body = encode_payload({"event_id": "e1"})
    headers = {
        "X-Event-Id": "e1",
        "X-Event-Type": "booking.created",
        "X-Signature": sign_payload(body),
    }
    async with AsyncClient(transport=ASGITransport(app=mock_app), base_url="http://mock") as client:
        first = await client.post("/webhook", content=body, headers=headers)
        second = await client.post("/webhook", content=body, headers=headers)
        forged = await client.post(
            "/webhook", content=body, headers={**headers, "X-Signature": "sha256=bad"}
        )
    assert first.json() == {"ok": True, "duplicate": False}
    assert second.json() == {"ok": True, "duplicate": True}
    assert forged.status_code == 401
```

## Что покрыто

| Требование задачи | Тест |
|---|---|
| Вход по телефону, код 0000 | `test_auth.py` |
| Расписание, форматы, лимит | `test_schedule.py` |
| Исключить превышение лимита | `test_group_slot_never_overbooked`, `test_individual_slot_allows_one_client` |
| Отмена освобождает место | `test_cancel_frees_the_place`, `test_parallel_double_cancel_frees_place_once` |
| Записи к разным администраторам | `test_client_sees_bookings_to_different_admins` |
| Webhook при создании записи | `test_booking_creates_webhook_event`, `test_webhooks.py` |

Тесты не покрывают интерфейс и запуск в Docker: их проверяйте руками по [главе 10](10-ui.md) и
[главе 12](12-delivery.md).

**Готово, когда** `pytest` проходит целиком: 28 тестов, включая тест на гонку.

← [Шаг 10](10-ui.md) · [Шаг 12 →](12-delivery.md)
