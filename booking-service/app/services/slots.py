"""Расчёт слотов по расписанию администратора."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Admin, Slot

SLOT_DURATION = timedelta(minutes=60)  # длительность записи фиксирована


def booking_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Интервал, в котором можно записаться: от текущего момента на N дней вперёд."""
    now = now or datetime.now(UTC)
    return now, now + timedelta(days=settings.booking_horizon_days)


def generate_slot_starts(admin: Admin, start: datetime, end: datetime) -> list[datetime]:
    """Начала всех слотов по правилам расписания в полуинтервале [start, end), в UTC.

    Слоты считаются в часовом поясе администратора: «9:00 по Москве» остаётся 9:00
    по Москве, в каком бы поясе ни находился клиент.
    """
    tz = ZoneInfo(admin.timezone)
    rules = {wh.weekday: wh for wh in admin.working_hours}
    day = start.astimezone(tz).date()
    last_day = end.astimezone(tz).date()
    result: list[datetime] = []
    while day <= last_day:
        wh = rules.get(day.weekday())
        if wh is not None:
            slot = datetime.combine(day, wh.start_time, tzinfo=tz)
            day_end = datetime.combine(day, wh.end_time, tzinfo=tz)
            while slot + SLOT_DURATION <= day_end:
                slot_utc = slot.astimezone(UTC)
                if start <= slot_utc < end:
                    result.append(slot_utc)
                slot += SLOT_DURATION
        day += timedelta(days=1)
    return result


def is_schedule_slot(admin: Admin, starts_at: datetime) -> bool:
    """Проверяет, что время — начало реального слота, а не произвольный момент."""
    return starts_at in generate_slot_starts(admin, starts_at, starts_at + timedelta(seconds=1))


async def list_slots(
    session: AsyncSession, admin: Admin, date_from: date | None, date_to: date | None
) -> list[dict]:
    tz = ZoneInfo(admin.timezone)
    start, end = booking_window()
    if date_from:
        start = max(start, datetime.combine(date_from, time.min, tzinfo=tz))
    if date_to:
        end = min(end, datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=tz))

    starts = generate_slot_starts(admin, start, end)
    if not starts:
        return []

    # Строки есть только у слотов, на которые уже записывались. Остальные свободны.
    rows = await session.execute(
        select(Slot.starts_at, Slot.capacity, Slot.booked_count).where(
            Slot.admin_id == admin.id, Slot.starts_at.between(starts[0], starts[-1])
        )
    )
    existing = {row.starts_at: row for row in rows}

    slots = []
    for slot_start in starts:
        row = existing.get(slot_start)
        capacity = row.capacity if row else admin.capacity
        booked = row.booked_count if row else 0
        slots.append(
            {
                "starts_at": slot_start,
                "ends_at": slot_start + SLOT_DURATION,
                "capacity": capacity,
                "free": max(capacity - booked, 0),
            }
        )
    return slots
