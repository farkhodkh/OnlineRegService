# Шаг 8. Кабинет клиента и отмена (≈45 мин)

## Что сделать

- `GET /api/me/bookings` — все записи клиента, в том числе к разным администраторам.
- `POST /api/me/bookings/{id}/cancel` — отмена. Отменить можно только свою, активную и будущую запись.
  В одной транзакции:
  - `status = 'cancelled'`, `cancelled_at = now()`;
  - `booked_count = booked_count − 1`;
  - событие `booking.cancelled` в `webhook_events`.
- `list_admin_bookings` — ближайшие записи для кабинета администратора ([глава 05](05-schedule.md)).

Освободившееся место сразу видно в списке слотов ([глава 06](06-slots.md)): он читает `booked_count`.

**Защита от двойной отмены.** Если клиент дважды быстро нажмёт «Отменить», оба запроса пройдут
проверку статуса. Поэтому сама отмена — условный `UPDATE … WHERE status = 'active'`: строку изменит
только первый запрос, второй получит 409, и место освободится ровно один раз.

## Файлы

#### `app/services/my_bookings.py`

```python
"""Списки записей и отмена."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Conflict, NotFound
from app.models import Admin, Booking, BookingStatus, Slot, User, WebhookEvent
from app.services.webhooks import booking_payload


async def list_client_bookings(session: AsyncSession, client: User) -> list[Booking]:
    """Все записи клиента, в том числе к разным администраторам."""
    result = await session.scalars(
        select(Booking)
        .join(Booking.slot)
        .where(Booking.client_id == client.id)
        .order_by(Slot.starts_at.desc())
    )
    return list(result)


async def list_admin_bookings(session: AsyncSession, admin: Admin) -> list[Booking]:
    """Активные записи к администратору, начиная со вчерашнего дня."""
    since = datetime.now(UTC) - timedelta(days=1)
    result = await session.scalars(
        select(Booking)
        .join(Booking.slot)
        .where(
            Slot.admin_id == admin.id,
            Slot.starts_at >= since,
            Booking.status == BookingStatus.active,
        )
        .order_by(Slot.starts_at)
    )
    return list(result)


async def cancel_booking(
    session: AsyncSession, client: User, booking_id: int
) -> tuple[Booking, uuid.UUID]:
    booking = await session.get(Booking, booking_id)
    if booking is None or booking.client_id != client.id:
        raise NotFound("Запись не найдена")  # чужую запись не показываем: 404, а не 403
    if booking.status is BookingStatus.cancelled:
        raise Conflict("Запись уже отменена")
    if booking.slot.starts_at <= datetime.now(UTC):
        raise Conflict("Нельзя отменить прошедшую запись")

    # Условный UPDATE защищает от двойной отмены параллельными запросами:
    # место освободится ровно один раз.
    cancelled_id = await session.scalar(
        update(Booking)
        .where(Booking.id == booking.id, Booking.status == BookingStatus.active)
        .values(status=BookingStatus.cancelled, cancelled_at=func.now())
        .returning(Booking.id)
        .execution_options(synchronize_session=False)
    )
    if cancelled_id is None:
        await session.rollback()
        raise Conflict("Запись уже отменена")

    await session.execute(
        update(Slot)
        .where(Slot.id == booking.slot_id)
        .values(booked_count=Slot.booked_count - 1)
        .execution_options(synchronize_session=False)
    )

    event_id = uuid.uuid4()
    session.add(
        WebhookEvent(
            id=event_id,
            event_type="booking.cancelled",
            payload=booking_payload(
                "booking.cancelled",
                event_id=event_id,
                booking_id=booking.id,
                status="cancelled",
                starts_at=booking.slot.starts_at,
                admin=booking.slot.admin,
                client=client,
            ),
        )
    )
    await session.commit()
    await session.refresh(booking)
    return booking, event_id
```

#### `app/api/me.py`

```python
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_user
from app.models import User
from app.schemas.booking import BookingOut
from app.services import webhooks
from app.services.my_bookings import cancel_booking, list_client_bookings

router = APIRouter(prefix="/api/me", tags=["Личный кабинет"])


@router.get("/bookings", response_model=list[BookingOut], summary="Мои записи")
async def my_bookings(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> list[BookingOut]:
    return [BookingOut.from_booking(b) for b in await list_client_bookings(session, user)]


@router.post("/bookings/{booking_id}/cancel", response_model=BookingOut, summary="Отменить запись")
async def cancel(
    booking_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> BookingOut:
    booking, event_id = await cancel_booking(session, user, booking_id)
    await webhooks.enqueue_delivery(event_id)
    return BookingOut.from_booking(booking)
```

## Ответы

| Ситуация | Код |
|---|---|
| Отменено | 200 |
| Чужая или несуществующая запись | 404 (не 403: не раскрываем, что запись существует) |
| Уже отменена или в прошлом | 409 |

**Готово, когда** клиент видит записи к нескольким администраторам, а после отмены место снова
доступно и тот же клиент может записаться на это время повторно.

← [Шаг 7](07-booking.md) · [Шаг 9 →](09-webhook.md)
