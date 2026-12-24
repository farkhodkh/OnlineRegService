# Шаг 6. Расчёт свободных слотов (≈1,5 ч)

## Идея

Слоты не хранятся заранее. Список строится на лету из правил расписания, а строка в таблице `slots`
появляется только при первой записи на это время ([глава 07](07-booking.md)). Так не нужно заполнять
таблицу на месяцы вперёд и пересоздавать слоты при смене расписания.

`GET /api/public/{slug}/slots?from=&to=`:

1. По `working_hours` генерирует часовые слоты в часовом поясе администратора (`zoneinfo`) и переводит их в UTC.
2. Ограничивает интервал окном записи: от текущего момента на 30 дней вперёд. Прошедшие слоты отбрасываются.
3. Одним запросом подтягивает `booked_count` из `slots`. Слоты без строки в таблице свободны полностью.
4. Отдаёт `starts_at`, `ends_at`, `capacity` и `free = capacity − booked_count`. Занятые слоты тоже
   возвращаются (с `free = 0`), чтобы интерфейс показал «мест нет».

Ещё нужен `GET /api/public/{slug}`: название, имя администратора и формат для шапки страницы.
Оба эндпоинта — в `app/api/public.py` ([глава 07](07-booking.md)).

## Файлы

#### `app/services/slots.py`

```python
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
```

Две детали:

- **Часовой пояс.** «9:00 по Москве» остаётся 9:00 по Москве, где бы ни находился клиент. Поэтому слоты
  считаются в поясе администратора, а хранятся и передаются в UTC.
- **`is_schedule_slot`** переиспользует генератор, чтобы проверить, что присланное время — начало
  реального слота, а не произвольный момент вроде 10:30.

#### `app/schemas/public.py`

```python
from datetime import datetime

from pydantic import BaseModel

from app.models import Admin, BookingFormat


class PublicAdminOut(BaseModel):
    slug: str
    title: str  # название бизнеса или имя администратора
    admin_name: str
    format: BookingFormat
    capacity: int
    timezone: str
    duration_minutes: int = 60

    @classmethod
    def from_admin(cls, admin: Admin) -> "PublicAdminOut":
        return cls(
            slug=admin.slug,
            title=admin.display_name,
            admin_name=admin.user.full_name,
            format=admin.format,
            capacity=admin.capacity,
            timezone=admin.timezone,
        )


class SlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime
    capacity: int
    free: int  # сколько мест ещё можно занять
```

## Как проверить

```bash
curl "localhost:8000/api/public/<slug>/slots?from=2026-12-28&to=2026-12-28"
```

Для расписания 9:00–18:00 придёт 9 слотов: с 9:00 до 17:00, последний заканчивается в 18:00.

**Готово, когда** список слотов совпадает с расписанием, не содержит прошедших и показывает верное
число свободных мест.

← [Шаг 5](05-schedule.md) · [Шаг 7 →](07-booking.md)
