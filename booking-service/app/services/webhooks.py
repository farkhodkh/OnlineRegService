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
