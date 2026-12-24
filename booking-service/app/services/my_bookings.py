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
