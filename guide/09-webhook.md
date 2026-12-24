# Шаг 9. Webhook (≈1,5 ч, глава 06)

## Как устроено

1. Событие пишется в `webhook_events` в той же транзакции, что и запись (паттерн outbox,
   [глава 07](07-booking.md)). Запись и событие либо сохраняются вместе, либо не сохраняются вовсе.
2. После коммита API вызывает `enqueue_delivery(event_id)` → задача Celery `deliver_webhook`.
3. Воркер отправляет POST на `WEBHOOK_URL` с заголовками:
   - `X-Signature: sha256=<HMAC-SHA256 тела>` — получатель проверяет, что запрос от нас и не изменён;
   - `X-Event-Id` — получатель отбрасывает дубликаты (доставка «как минимум один раз»);
   - `X-Event-Type` — `booking.created` или `booking.cancelled`.
4. При ошибке — повторы с экспоненциальной задержкой: 5, 10, 20, 40, 80 секунд. После пятой неудачи
   событие получает статус `failed`.
5. Celery beat раз в минуту переотправляет события, которые висят в `pending` дольше 10 минут. Это
   страховка на случай, если API упал между коммитом и постановкой в очередь или брокер был недоступен.
6. `webhook-mock` — отдельный маленький FastAPI-сервис: проверяет подпись, отбрасывает дубликаты
   и показывает полученные события на http://localhost:9000. Вместо него можно указать webhook.site
   в переменной `WEBHOOK_URL`.

## Файлы

#### `app/services/webhooks.py`

```python
"""Формирование, подпись и постановка в очередь вебхуков."""

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from datetime import UTC, datetime

from app.config import settings
from app.models import Admin, User
from app.services.slots import SLOT_DURATION

logger = logging.getLogger(__name__)


def booking_payload(
    event_type: str,
    *,
    event_id: uuid.UUID,
    booking_id: int,
    status: str,
    starts_at: datetime,
    admin: Admin,
    client: User,
) -> dict:
    return {
        "event_id": str(event_id),
        "event_type": event_type,
        "occurred_at": datetime.now(UTC).isoformat(),
        "booking": {
            "id": booking_id,
            "status": status,
            "starts_at": starts_at.isoformat(),
            "ends_at": (starts_at + SLOT_DURATION).isoformat(),
            "duration_minutes": int(SLOT_DURATION.total_seconds() // 60),
        },
        "admin": {
            "slug": admin.slug,
            "title": admin.display_name,
            "format": admin.format.value,
            "phone": admin.user.phone,
        },
        "client": {
            "first_name": client.first_name,
            "last_name": client.last_name,
            "phone": client.phone,
        },
    }


def encode_payload(payload: dict) -> bytes:
    """Тело запроса. Подписываются именно эти байты."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def sign_payload(body: bytes, secret: str | None = None) -> str:
    """HMAC-SHA256: получатель проверяет, что запрос пришёл от нас и не изменён."""
    key = (secret or settings.webhook_secret).encode()
    return "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()


async def enqueue_delivery(event_id: uuid.UUID) -> None:
    """Ставит доставку в очередь Celery.

    Ошибка брокера не ломает бронирование: событие уже лежит в таблице webhook_events,
    его подберёт периодическая задача resend_stuck_webhooks.
    """
    from app.worker import deliver_webhook  # локальный импорт: worker импортирует этот модуль

    try:
        # .delay() блокирующий, поэтому выносим его из цикла событий в поток.
        await asyncio.to_thread(deliver_webhook.delay, str(event_id))
    except Exception:
        logger.exception("Не удалось поставить вебхук %s в очередь", event_id)
```

`.delay()` у Celery блокирующий, поэтому в асинхронном эндпоинте он вызывается через
`asyncio.to_thread`. Если брокер недоступен, ошибка пишется в лог, а запись всё равно создаётся.

#### `app/worker.py`

```python
"""Celery-воркер: доставка вебхуков с повторными попытками.

Запуск: celery -A app.worker worker --beat --loglevel=info
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from celery import Celery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.models import WebhookEvent, WebhookStatus
from app.services.webhooks import encode_payload, sign_payload

celery_app = Celery("booking", broker=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # задача подтверждается после выполнения: не теряется при падении
    timezone="UTC",
    # Если брокер недоступен, API не должен долго висеть на .delay().
    task_publish_retry_policy={"max_retries": 2, "interval_start": 0, "interval_step": 0.5},
    beat_schedule={
        "resend-stuck-webhooks": {
            "task": "app.worker.resend_stuck_webhooks",
            "schedule": 60.0,
        }
    },
)


class WebhookDeliveryError(Exception):
    pass


def _session_factory():
    # Каждый вызов asyncio.run() создаёт новый цикл событий, а соединения asyncpg
    # к циклу привязаны. Поэтому движок без пула и закрывается после задачи.
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def deliver_event(
    event_id: uuid.UUID,
    *,
    final_attempt: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> WebhookStatus | None:
    engine, session_factory = _session_factory()
    try:
        async with session_factory() as session:
            # SKIP LOCKED: если событие уже доставляет другой процесс, просто выходим.
            event = await session.scalar(
                select(WebhookEvent)
                .where(WebhookEvent.id == event_id)
                .with_for_update(skip_locked=True)
            )
            if event is None or event.status is WebhookStatus.delivered:
                return None

            body = encode_payload(event.payload)
            headers = {
                "Content-Type": "application/json",
                "X-Event-Id": str(event.id),  # получатель отбрасывает дубликаты по этому id
                "X-Event-Type": event.event_type,
                "X-Signature": sign_payload(body),
            }
            event.attempts += 1
            try:
                async with httpx.AsyncClient(
                    timeout=settings.webhook_timeout_seconds, transport=transport
                ) as client:
                    response = await client.post(
                        settings.webhook_url, content=body, headers=headers
                    )
                    response.raise_for_status()
            except httpx.HTTPError as exc:
                event.last_error = f"{type(exc).__name__}: {exc}"[:1000]
                event.status = WebhookStatus.failed if final_attempt else WebhookStatus.pending
                await session.commit()
                raise WebhookDeliveryError(event.last_error) from exc

            event.status = WebhookStatus.delivered
            event.delivered_at = datetime.now(UTC)
            event.last_error = None
            await session.commit()
            return event.status
    finally:
        await engine.dispose()


@celery_app.task(
    bind=True,
    autoretry_for=(WebhookDeliveryError,),
    retry_backoff=5,  # 5, 10, 20, 40, 80 секунд (со случайным разбросом)
    retry_backoff_max=300,
    retry_jitter=True,
    max_retries=5,
)
def deliver_webhook(self, event_id: str) -> str | None:
    final_attempt = self.request.retries >= self.max_retries
    status = asyncio.run(deliver_event(uuid.UUID(event_id), final_attempt=final_attempt))
    return status.value if status else None


async def _stuck_event_ids(older_than: timedelta) -> list[uuid.UUID]:
    engine, session_factory = _session_factory()
    try:
        async with session_factory() as session:
            result = await session.scalars(
                select(WebhookEvent.id)
                .where(
                    WebhookEvent.status == WebhookStatus.pending,
                    WebhookEvent.created_at < datetime.now(UTC) - older_than,
                )
                .order_by(WebhookEvent.created_at)
                .limit(100)
            )
            return list(result)
    finally:
        await engine.dispose()


@celery_app.task
def resend_stuck_webhooks() -> int:
    """Страховка: события, которые не попали в очередь (например, упал API после коммита)."""
    event_ids = asyncio.run(_stuck_event_ids(timedelta(minutes=10)))
    for event_id in event_ids:
        deliver_webhook.delay(str(event_id))
    return len(event_ids)
```

Задачи Celery синхронные, а модели и драйвер — асинхронные. Поэтому задача запускает корутину через
`asyncio.run()`. Каждый такой вызов создаёт новый цикл событий, а соединения asyncpg к нему привязаны,
поэтому движок создаётся без пула (`NullPool`) и закрывается после задачи.

`SELECT … FOR UPDATE SKIP LOCKED` не даёт двум процессам (повтору и периодической задаче) одновременно
доставлять одно и то же событие.

#### `webhook_mock/main.py`

```python
"""Имитация внешней системы: принимает вебхуки, проверяет подпись и показывает события.

Запуск: uvicorn webhook_mock.main:app --port 9000
"""

import hashlib
import hmac
import json
import os
import random
from collections import deque
from datetime import UTC, datetime
from html import escape

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

SECRET = os.getenv("WEBHOOK_SECRET", "webhook-secret")
FAIL_RATE = float(os.getenv("MOCK_FAIL_RATE", "0"))  # доля ответов 503, чтобы показать повторы

app = FastAPI(title="Webhook mock")
events: deque[dict] = deque(maxlen=200)
seen_ids: set[str] = set()


@app.post("/webhook")
async def receive(
    request: Request,
    x_signature: str = Header(),
    x_event_id: str = Header(),
    x_event_type: str = Header(default=""),
) -> dict:
    body = await request.body()
    expected = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_signature):
        raise HTTPException(401, "Неверная подпись")
    if random.random() < FAIL_RATE:
        raise HTTPException(503, "Имитация сбоя")

    duplicate = x_event_id in seen_ids  # повторная доставка того же события
    if not duplicate:
        seen_ids.add(x_event_id)
        events.appendleft(
            {
                "received_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "event_id": x_event_id,
                "event_type": x_event_type,
                "payload": json.loads(body),
            }
        )
    return {"ok": True, "duplicate": duplicate}


@app.get("/events")
async def list_events() -> list[dict]:
    return list(events)


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    rows = (
        "".join(
            f"<tr><td>{escape(e['received_at'])}</td><td>{escape(e['event_type'])}</td>"
            f"<td><pre>{escape(json.dumps(e['payload'], ensure_ascii=False, indent=2))}</pre>"
            "</td></tr>"
            for e in events
        )
        or '<tr><td colspan="3">Событий пока нет</td></tr>'
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Webhook mock</title>
<style>
body{{font-family:system-ui,sans-serif;margin:2rem}}
table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #ddd;padding:.5rem;vertical-align:top;text-align:left}}
pre{{margin:0}}
</style>
</head><body><h1>Полученные вебхуки</h1><p>Страница обновляется каждые 5 секунд.</p>
<table><tr><th>Получено (UTC)</th><th>Событие</th><th>Данные</th></tr>{rows}</table>
</body></html>"""
```

## Пример тела вебхука

```json
{
  "event_id": "54a7c9de-3e58-49c0-8945-de5573842773",
  "event_type": "booking.created",
  "occurred_at": "2026-12-24T09:59:44.707383+00:00",
  "booking": {
    "id": 1,
    "status": "active",
    "starts_at": "2026-12-24T10:00:00+00:00",
    "ends_at": "2026-12-24T11:00:00+00:00",
    "duration_minutes": 60
  },
  "admin": {"slug": "demo-yoga", "title": "Студия йоги «Баланс»", "format": "group", "phone": "+79990000000"},
  "client": {"first_name": "Пётр", "last_name": "Сидоров", "phone": "+79997770001"}
}
```

## Как проверить

```bash
docker compose up -d --build
# создайте запись через интерфейс или API, затем:
curl localhost:9000/events
docker compose exec postgres psql -U app -d booking -c "select event_type, status, attempts from webhook_events"
```

Чтобы увидеть повторы, запустите мок со сбоями: `MOCK_FAIL_RATE=0.7 docker compose up -d webhook-mock`
и смотрите `docker compose logs -f worker`.

**Важно:** не отправляйте HTTP-запрос внутри транзакции бронирования. Внешняя система не должна
задерживать запись и не должна её ломать.

**Готово, когда** после записи событие появляется в `webhook-mock`, а при выключенном моке
доставляется после его запуска.

← [Шаг 8](08-client-cabinet.md) · [Шаг 10 →](10-ui.md)
