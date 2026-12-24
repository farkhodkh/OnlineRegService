# Шаг 5. Регистрация администратора и расписание (≈1,5 ч, главы 02, 03)

## Эндпоинты

| Метод | Путь | Что делает |
|---|---|---|
| POST | `/api/admin/register` | имя, фамилия, название бизнеса → профиль и уникальный `slug` |
| GET | `/api/admin/schedule` | профиль, расписание и ссылка |
| PUT | `/api/admin/schedule` | сохранить формат, лимит, часовой пояс и рабочие часы |
| GET | `/api/admin/bookings` | ближайшие записи (сервис — в [главе 08](08-client-cabinet.md)) |

Порядок для администратора: вход по телефону ([глава 04](04-auth.md)) → `register` → `PUT schedule`.
В ответе всегда есть `link` вида `http://localhost:8000/b/{slug}`, а `is_configured` показывает,
сохранено ли расписание.

## Валидация в Pydantic

- время задаётся целыми часами (запись фиксированная, 60 минут);
- конец рабочего дня позже начала;
- для `individual` лимит принудительно равен 1, для `group` — не меньше 2;
- дни недели не повторяются;
- часовой пояс существует в базе `zoneinfo`.

Pydantic возвращает понятные ошибки 422 до того, как запрос дойдёт до базы.

## Файлы

#### `app/schemas/admin.py`

```python
from datetime import datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import settings
from app.models import Admin, Booking, BookingFormat, BookingStatus
from app.services.slots import SLOT_DURATION


class AdminRegisterIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    business_name: str | None = Field(default=None, max_length=200)

    @field_validator("business_name")
    @classmethod
    def _empty_to_none(cls, value: str | None) -> str | None:
        return value or None


class WorkingHoursIn(BaseModel):
    weekday: int = Field(ge=0, le=6, description="0 — понедельник, 6 — воскресенье")
    start: time = Field(examples=["09:00"])
    end: time = Field(examples=["18:00"])

    @field_validator("start", "end")
    @classmethod
    def _whole_hours(cls, value: time) -> time:
        if value.minute or value.second or value.microsecond:
            raise ValueError("Время указывается целыми часами: запись длится 60 минут")
        return value

    @model_validator(mode="after")
    def _check_interval(self) -> "WorkingHoursIn":
        if self.end <= self.start:
            raise ValueError("Конец рабочего дня должен быть позже начала")
        return self


class ScheduleIn(BaseModel):
    timezone: str = Field(default="Europe/Moscow", examples=["Europe/Moscow"])
    format: BookingFormat
    capacity: int = Field(default=1, ge=1, le=100, description="Максимум участников в группе")
    working_hours: list[WorkingHoursIn] = Field(min_length=1)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Неизвестный часовой пояс") from None
        return value

    @model_validator(mode="after")
    def _check_format(self) -> "ScheduleIn":
        weekdays = [wh.weekday for wh in self.working_hours]
        if len(weekdays) != len(set(weekdays)):
            raise ValueError("Каждый день недели можно указать только один раз")
        if self.format is BookingFormat.individual:
            self.capacity = 1
        elif self.capacity < 2:
            raise ValueError("Для группового формата укажите не меньше 2 участников")
        return self


class WorkingHoursOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    weekday: int
    start: time = Field(validation_alias="start_time")
    end: time = Field(validation_alias="end_time")


class AdminOut(BaseModel):
    slug: str
    link: str
    phone: str
    first_name: str
    last_name: str
    business_name: str | None
    timezone: str
    format: BookingFormat
    capacity: int
    working_hours: list[WorkingHoursOut]
    is_configured: bool  # расписание уже сохранено, ссылкой можно делиться

    @classmethod
    def from_admin(cls, admin: Admin) -> "AdminOut":
        return cls(
            slug=admin.slug,
            link=f"{settings.public_base_url}/b/{admin.slug}",
            phone=admin.user.phone,
            first_name=admin.user.first_name,
            last_name=admin.user.last_name,
            business_name=admin.business_name,
            timezone=admin.timezone,
            format=admin.format,
            capacity=admin.capacity,
            working_hours=[WorkingHoursOut.model_validate(wh) for wh in admin.working_hours],
            is_configured=bool(admin.working_hours),
        )


class AdminBookingOut(BaseModel):
    id: int
    status: BookingStatus
    starts_at: datetime
    ends_at: datetime
    client_name: str
    client_phone: str

    @classmethod
    def from_booking(cls, booking: Booking) -> "AdminBookingOut":
        return cls(
            id=booking.id,
            status=booking.status,
            starts_at=booking.slot.starts_at,
            ends_at=booking.slot.starts_at + SLOT_DURATION,
            client_name=booking.client.full_name,
            client_phone=booking.client.phone,
        )
```

`AdminBookingOut` нужен эндпоинту `/api/admin/bookings`, поэтому лежит здесь же.

#### `app/services/admins.py`

```python
"""Регистрация администратора и сохранение расписания."""

import secrets

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Conflict
from app.models import Admin, User, WorkingHours
from app.schemas.admin import AdminRegisterIn, ScheduleIn


async def generate_slug(session: AsyncSession) -> str:
    """Короткий случайный идентификатор календаря: его трудно угадать перебором."""
    while True:
        slug = secrets.token_urlsafe(6)
        if not await session.scalar(select(Admin.id).where(Admin.slug == slug)):
            return slug


async def register_admin(session: AsyncSession, user: User, data: AdminRegisterIn) -> Admin:
    if await session.scalar(select(Admin.id).where(Admin.user_id == user.id)):
        raise Conflict("Вы уже зарегистрированы как администратор")
    user.first_name = data.first_name
    user.last_name = data.last_name
    admin = Admin(
        user=user,
        business_name=data.business_name,
        slug=await generate_slug(session),
        working_hours=[],
    )
    session.add(admin)
    await session.commit()
    return admin


async def save_schedule(session: AsyncSession, admin: Admin, data: ScheduleIn) -> Admin:
    """Полностью заменяет рабочие часы. Уже созданные слоты и записи не трогаем."""
    admin.timezone = data.timezone
    admin.format = data.format
    admin.capacity = data.capacity
    # Сначала удаляем старые часы отдельным запросом, иначе вставка того же дня недели
    # нарушит уникальность (admin_id, weekday) раньше, чем ORM удалит старую строку.
    await session.execute(delete(WorkingHours).where(WorkingHours.admin_id == admin.id))
    session.add_all(
        WorkingHours(admin_id=admin.id, weekday=wh.weekday, start_time=wh.start, end_time=wh.end)
        for wh in data.working_hours
    )
    await session.commit()
    await session.refresh(admin, ["working_hours"])
    return admin
```

**Почему старые часы удаляются отдельным запросом.** Если просто заменить коллекцию
`admin.working_hours`, ORM сначала вставит новые строки и только потом удалит старые — и вставка того же
дня недели нарушит уникальность `(admin_id, weekday)`.

**Изменение расписания и существующие записи.** Слоты и записи при сохранении не трогаются. Записи
остаются в силе, новые правила действуют для новых бронирований.

#### `app/api/admin.py`

```python
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_admin, get_current_user
from app.models import Admin, User
from app.schemas.admin import AdminBookingOut, AdminOut, AdminRegisterIn, ScheduleIn
from app.services.admins import register_admin, save_schedule
from app.services.my_bookings import list_admin_bookings

router = APIRouter(prefix="/api/admin", tags=["Администратор"])


@router.post("/register", response_model=AdminOut, status_code=201, summary="Регистрация")
async def register(
    data: AdminRegisterIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AdminOut:
    admin = await register_admin(session, user, data)
    return AdminOut.from_admin(admin)


@router.get("/schedule", response_model=AdminOut, summary="Профиль и расписание")
async def get_schedule(admin: Admin = Depends(get_current_admin)) -> AdminOut:
    return AdminOut.from_admin(admin)


@router.put("/schedule", response_model=AdminOut, summary="Сохранить расписание")
async def update_schedule(
    data: ScheduleIn,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminOut:
    admin = await save_schedule(session, admin, data)
    return AdminOut.from_admin(admin)


@router.get("/bookings", response_model=list[AdminBookingOut], summary="Ближайшие записи")
async def admin_bookings(
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
) -> list[AdminBookingOut]:
    bookings = await list_admin_bookings(session, admin)
    return [AdminBookingOut.from_booking(b) for b in bookings]
```

## Как проверить

```bash
TOKEN=...   # из /api/auth/verify
curl -X POST localhost:8000/api/admin/register -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d '{"first_name":"Анна","last_name":"Смирнова"}'
curl -X PUT localhost:8000/api/admin/schedule -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"format":"group","capacity":5,"working_hours":[{"weekday":0,"start":"09:00","end":"18:00"}]}'
```

**Готово, когда** администратор регистрируется, сохраняет расписание и получает уникальную ссылку,
а некорректное расписание отклоняется с 422.

← [Шаг 4](04-auth.md) · [Шаг 6 →](06-slots.md)
