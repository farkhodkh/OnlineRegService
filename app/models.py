"""Все модели: 
    пользователи, 
    администраторы, 
    расписание, 
    слоты, 
    записи
"""

import enum
import uuid
from datetime import datetime, time

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class BookingFormat(enum.StrEnum):
    individual = "individual"  # один клиент на время
    group = "group"  # несколько клиентов, не больше capacity


class BookingStatus(enum.StrEnum):
    active = "active"
    cancelled = "cancelled"


class WebhookStatus(enum.StrEnum):
    pending = "pending"
    delivered = "delivered"
    failed = "failed"


class User(Base):
    """Любой человек, вошедший по номеру телефона: и администратор, и клиент."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(16), unique=True)  # E.164: +79990000000
    first_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    last_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class Admin(Base):
    """Профиль администратора: бизнес, ссылка на календарь и формат записи."""

    __tablename__ = "admins"
    __table_args__ = (CheckConstraint("capacity >= 1", name="ck_admins_capacity_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    business_name: Mapped[str | None] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(32), unique=True)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow")
    format: Mapped[BookingFormat] = mapped_column(
        Enum(BookingFormat, name="booking_format"), default=BookingFormat.individual
    )
    capacity: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # lazy="joined"/"selectin": связи грузятся сразу, без ленивых запросов,
    # которые в асинхронном SQLAlchemy недоступны.
    user: Mapped[User] = relationship(lazy="joined")
    working_hours: Mapped[list["WorkingHours"]] = relationship(
        cascade="all, delete-orphan", order_by="WorkingHours.weekday", lazy="selectin"
    )

    @property
    def display_name(self) -> str:
        return self.business_name or self.user.full_name


class WorkingHours(Base):
    """Рабочие часы в один день недели (одна запись на день)."""

    __tablename__ = "working_hours"
    __table_args__ = (
        UniqueConstraint("admin_id", "weekday", name="uq_working_hours_admin_weekday"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_working_hours_weekday"),
        CheckConstraint("end_time > start_time", name="ck_working_hours_interval"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"))
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0 — понедельник
    start_time: Mapped[time] = mapped_column(Time)
    end_time: Mapped[time] = mapped_column(Time)


class Slot(Base):
    """Конкретное время у администратора. Строка создаётся при первой записи."""

    __tablename__ = "slots"
    __table_args__ = (
        UniqueConstraint("admin_id", "starts_at", name="uq_slots_admin_starts_at"),
        CheckConstraint(
            "booked_count >= 0 AND booked_count <= capacity", name="ck_slots_booked_count"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id", ondelete="CASCADE"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int] = mapped_column(Integer)
    booked_count: Mapped[int] = mapped_column(Integer, default=0)

    admin: Mapped[Admin] = relationship(lazy="joined")


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        # Один клиент — одна активная запись на слот. Отменённые не мешают записаться снова.
        Index(
            "uq_bookings_active_client_slot",
            "slot_id",
            "client_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[BookingStatus] = mapped_column(
        Enum(BookingStatus, name="booking_status"), default=BookingStatus.active
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    slot: Mapped[Slot] = relationship(lazy="joined")
    client: Mapped[User] = relationship(lazy="joined")


class WebhookEvent(Base):
    """Outbox: событие для внешней системы, записанное в одной транзакции с бронированием."""

    __tablename__ = "webhook_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[WebhookStatus] = mapped_column(
        Enum(WebhookStatus, name="webhook_status"), default=WebhookStatus.pending, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))