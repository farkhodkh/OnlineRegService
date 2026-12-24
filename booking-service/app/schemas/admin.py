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
