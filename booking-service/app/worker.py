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
