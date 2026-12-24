# Шаг 7. Бронирование без переполнения (≈1,5 ч). Самый важный шаг

## Алгоритм

`POST /api/public/{slug}/bookings {starts_at}` (нужна авторизация). Всё выполняется **в одной транзакции**:

```sql
-- 0) проверить в Python: имя указано, время в будущем, в окне записи и попадает в расписание
-- 1) создать слот, если его ещё нет
INSERT INTO slots (admin_id, starts_at, capacity, booked_count)
VALUES (:a, :t, :cap, 0) ON CONFLICT (admin_id, starts_at) DO NOTHING;
-- 2) атомарно занять место
UPDATE slots SET booked_count = booked_count + 1
WHERE admin_id = :a AND starts_at = :t AND booked_count < capacity
RETURNING id;            -- 0 строк → 409 «мест нет»
-- 3) INSERT INTO bookings ...  (нарушение частичного индекса → 409 «вы уже записаны»)
-- 4) INSERT INTO webhook_events (event_type='booking.created', payload=...)
COMMIT;
```

**Почему это работает при одновременных запросах.** `UPDATE` блокирует строку слота. Второй запрос ждёт,
пока первый закончит транзакцию, и затем PostgreSQL заново проверяет условие `booked_count < capacity`
уже для нового значения. Проверка «прочитал количество, потом записал» в Python так не работает:
два запроса прочитают одно и то же значение и оба запишут.

**Почему откат при повторной записи безопасен.** Если клиент уже записан, `INSERT` в `bookings` падает
на частичном индексе, и `rollback()` откатывает в том числе увеличение `booked_count`. Место не теряется.

## Файлы

#### `app/schemas/booking.py`

```python
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, Field

from app.models import Booking, BookingFormat, BookingStatus
from app.services.slots import SLOT_DURATION


class BookingIn(BaseModel):
    # Время обязательно с часовым поясом: «10:00» без пояса неоднозначно.
    starts_at: AwareDatetime = Field(examples=["2026-12-26T10:00:00+03:00"])


class BookingOut(BaseModel):
    id: int
    status: BookingStatus
    starts_at: datetime
    ends_at: datetime
    admin_slug: str
    title: str
    admin_name: str
    format: BookingFormat
    timezone: str
    created_at: datetime
    cancelled_at: datetime | None

    @classmethod
    def from_booking(cls, booking: Booking) -> "BookingOut":
        admin = booking.slot.admin
        return cls(
            id=booking.id,
            status=booking.status,
            starts_at=booking.slot.starts_at,
            ends_at=booking.slot.starts_at + SLOT_DURATION,
            admin_slug=admin.slug,
            title=admin.display_name,
            admin_name=admin.user.full_name,
            format=admin.format,
            timezone=admin.timezone,
            created_at=booking.created_at,
            cancelled_at=booking.cancelled_at,
        )
```

`AwareDatetime` требует время с часовым поясом: строка `"2026-12-26T10:00:00"` без пояса неоднозначна
и будет отклонена.

#### `app/services/bookings.py`

```python
"""Создание записи с защитой от превышения лимита участников."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.errors import Conflict, InvalidRequest
from app.models import Admin, Booking, Slot, User, WebhookEvent
from app.services.slots import booking_window, is_schedule_slot
from app.services.webhooks import booking_payload


async def create_booking(
    session: AsyncSession, admin: Admin, client: User, starts_at: datetime
) -> tuple[Booking, uuid.UUID]:
    """Возвращает запись и id события для вебхука. Всё происходит в одной транзакции."""
    starts_at = starts_at.astimezone(UTC)
    window_start, window_end = booking_window()
    if not (client.first_name and client.last_name):
        raise InvalidRequest("Укажите имя и фамилию")
    if starts_at <= window_start:
        raise InvalidRequest("Нельзя записаться на прошедшее время")
    if starts_at > window_end:
        raise InvalidRequest(f"Запись открыта на {settings.booking_horizon_days} дней вперёд")
    if not is_schedule_slot(admin, starts_at):
        raise InvalidRequest("Это время не входит в расписание")

    # 1. Строка слота создаётся при первой записи на это время.
    await session.execute(
        insert(Slot)
        .values(admin_id=admin.id, starts_at=starts_at, capacity=admin.capacity, booked_count=0)
        .on_conflict_do_nothing(index_elements=["admin_id", "starts_at"])
    )

    # 2. Атомарно занимаем место. Условие booked_count < capacity проверяется самой базой
    #    под блокировкой строки, поэтому параллельные запросы не превысят лимит.
    slot_id = await session.scalar(
        update(Slot)
        .where(
            Slot.admin_id == admin.id,
            Slot.starts_at == starts_at,
            Slot.booked_count < Slot.capacity,
        )
        .values(booked_count=Slot.booked_count + 1)
        .returning(Slot.id)
        .execution_options(synchronize_session=False)
    )
    if slot_id is None:
        await session.rollback()
        raise Conflict("На это время мест нет")

    # 3. Сама запись. Частичный уникальный индекс не даст записаться дважды.
    booking = Booking(slot_id=slot_id, client_id=client.id)
    session.add(booking)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()  # откатывает и увеличение booked_count
        raise Conflict("Вы уже записаны на это время") from None

    # 4. Событие для внешней системы — в той же транзакции (паттерн outbox).
    event_id = uuid.uuid4()
    session.add(
        WebhookEvent(
            id=event_id,
            event_type="booking.created",
            payload=booking_payload(
                "booking.created",
                event_id=event_id,
                booking_id=booking.id,
                status="active",
                starts_at=starts_at,
                admin=admin,
                client=client,
            ),
        )
    )
    await session.commit()
    await session.refresh(booking, ["slot"])
    return booking, event_id
```

Функция `booking_payload` описана в [главе 09](09-webhook.md).

#### `app/api/public.py`

```python
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_user
from app.models import Admin, User
from app.schemas.booking import BookingIn, BookingOut
from app.schemas.public import PublicAdminOut, SlotOut
from app.services import webhooks
from app.services.bookings import create_booking
from app.services.slots import list_slots

router = APIRouter(prefix="/api/public", tags=["Запись по ссылке"])


async def admin_by_slug(slug: str, session: AsyncSession = Depends(get_session)) -> Admin:
    admin = await session.scalar(select(Admin).where(Admin.slug == slug))
    if admin is None:
        raise HTTPException(404, "Календарь не найден")
    return admin


@router.get("/{slug}", response_model=PublicAdminOut, summary="Информация о календаре")
async def public_admin(admin: Admin = Depends(admin_by_slug)) -> PublicAdminOut:
    return PublicAdminOut.from_admin(admin)


@router.get("/{slug}/slots", response_model=list[SlotOut], summary="Свободное время")
async def public_slots(
    admin: Admin = Depends(admin_by_slug),
    session: AsyncSession = Depends(get_session),
    date_from: date | None = Query(None, alias="from", description="Дата начала, ГГГГ-ММ-ДД"),
    date_to: date | None = Query(None, alias="to", description="Дата конца включительно"),
) -> list[dict]:
    return await list_slots(session, admin, date_from, date_to)


@router.post("/{slug}/bookings", response_model=BookingOut, status_code=201, summary="Записаться")
async def book(
    data: BookingIn,
    admin: Admin = Depends(admin_by_slug),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> BookingOut:
    booking, event_id = await create_booking(session, admin, user, data.starts_at)
    await webhooks.enqueue_delivery(event_id)  # после коммита, вне транзакции
    return BookingOut.from_booking(booking)
```

Вебхук ставится в очередь **после** коммита. Внутри транзакции нельзя ходить во внешние системы:
медленный или упавший получатель не должен задерживать или ломать бронирование.

## Ответы

| Ситуация | Код |
|---|---|
| Запись создана | 201 |
| Не указаны имя и фамилия | 422 |
| Время вне расписания, в прошлом или дальше окна записи | 422 |
| Мест нет | 409 |
| Клиент уже записан на этот слот | 409 |
| Нет токена | 401 |

**Готово, когда** запись создаётся, `booked_count` растёт, событие `booking.created` появляется
в `webhook_events`, а 10 одновременных запросов в группу на 3 места дают ровно 3 записи
(тест — в [главе 11](11-tests.md)).

← [Шаг 6](06-slots.md) · [Шаг 8 →](08-client-cabinet.md)
