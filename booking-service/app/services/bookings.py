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
