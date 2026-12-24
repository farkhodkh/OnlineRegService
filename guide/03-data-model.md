# Шаг 3. Модель данных и миграция (≈1,5 ч, глава 04)

## Таблицы

| Таблица | Поля | Ограничения |
|---|---|---|
| `users` | id, phone, first_name, last_name, created_at | `phone` unique, формат E.164 |
| `admins` | id, user_id, business_name?, slug, timezone, format (`individual`/`group`), capacity | `user_id` unique, `slug` unique, `capacity ≥ 1` |
| `working_hours` | id, admin_id, weekday (0–6), start_time, end_time | unique `(admin_id, weekday)`, `end_time > start_time` |
| `slots` | id, admin_id, starts_at (timestamptz), capacity, booked_count | unique `(admin_id, starts_at)`, `0 ≤ booked_count ≤ capacity` |
| `bookings` | id, slot_id, client_id, status (`active`/`cancelled`), created_at, cancelled_at | **частичный** unique `(slot_id, client_id) WHERE status='active'` |
| `webhook_events` | id (uuid), event_type, payload jsonb, status, attempts, last_error, created_at, delivered_at | индекс по `status` |

Решения, заложенные в схему:

- **Таблица `users` общая**: один и тот же телефон может быть и у администратора, и у клиента.
- **Частичный индекс** не даёт записаться дважды на один слот, но разрешает записаться снова после отмены.
- **`CHECK booked_count <= capacity`** — последняя линия защиты: даже ошибка в коде не переполнит слот.
- **`capacity` копируется в слот** при его создании. Если администратор потом сменит формат, уже
  существующие записи не сломаются.
- **`lazy="joined"` / `lazy="selectin"`** у связей: асинхронный SQLAlchemy не умеет лениво подгружать
  связи при обращении к атрибуту (ошибка `MissingGreenlet`), поэтому грузим их сразу.

## Модели

#### `app/models.py`

```python
"""ORM-модели: пользователи, администраторы, расписание, слоты, записи и outbox вебхуков."""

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
```

## Alembic

`prepend_sys_path = .` нужен, чтобы `env.py` смог импортировать пакет `app`. Без него — `ModuleNotFoundError: No module named 'app'`.

#### `alembic.ini`

```ini
[alembic]
script_location = migrations
prepend_sys_path = .
# Адрес базы берётся из app.config (переменная DATABASE_URL), а не отсюда.

[loggers]
keys = root,sqlalchemy,alembic

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARNING
handlers = console

[logger_sqlalchemy]
level = WARNING
handlers =
qualname = sqlalchemy.engine

[logger_alembic]
level = INFO
handlers =
qualname = alembic

[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic

[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
```

#### `migrations/env.py`

```python
"""Окружение Alembic для асинхронного драйвера asyncpg."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
```

#### `migrations/script.py.mako`

```mako
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
${imports if imports else ""}

revision: str = ${repr(up_revision)}
down_revision: str | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
```

Первую миграцию генерируем по моделям, а не пишем руками:

```bash
docker compose up -d postgres
alembic revision --autogenerate -m "initial schema" --rev-id 0001
```

> **Если `docker-compose.yml` лежит не в корне, а в `docker/`,** добавляйте к каждой команде
> `docker compose` ключ `-f docker/docker-compose.yml`:
> ```bash
> docker compose -f docker/docker-compose.yml up -d postgres
> ```
> Пути внутри compose-файла (`build`, тома) Docker считает от папки, где лежит сам файл.
> Подробности — в [главе 02](02-docker.md).

### ⚠️ Обязательная ручная правка: удаление ENUM в `downgrade()`

Автогенерация создаёт `downgrade()`, который удаляет таблицы, но **не удаляет типы `ENUM`**
(`booking_status`, `booking_format`, `webhook_status`). PostgreSQL хранит их отдельно от таблиц,
поэтому после отката они остаются в базе.

Ошибка не видна сразу: `alembic downgrade base` проходит успешно. Падает следующий `upgrade`:

```
sqlalchemy.exc.ProgrammingError: (asyncpg.exceptions.DuplicateObjectError)
type "webhook_status" already exists
[SQL: CREATE TYPE webhook_status AS ENUM ('pending', 'delivered', 'failed')]
```

Поэтому сгенерированный файл обязательно просмотрите и добавьте в конец `downgrade()`:

```python
    op.drop_table("users")
    # Типы ENUM Alembic сам не удаляет.
    for enum_name in ("booking_status", "booking_format", "webhook_status"):
        sa.Enum(name=enum_name).drop(op.get_bind(), checkfirst=True)
```

**Если вы уже наткнулись на ошибку.** Исправленный `downgrade()` старые типы не уберёт: откат
уже выполнен, таблиц нет, а типы остались. Удалите их вручную, затем повторите цикл миграций:

```bash
docker compose exec postgres psql -U app -d booking \
  -c "DROP TYPE IF EXISTS booking_status, booking_format, webhook_status;"
```

Или пересоздайте базу целиком, если данных в ней ещё нет: `docker compose down -v`
и `docker compose up -d postgres`.

Итоговый файл миграции:

#### `migrations/versions/0001_initial_schema.py`

```python
"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-24 12:56:00.819047
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("phone", sa.String(length=16), nullable=False),
        sa.Column("first_name", sa.String(length=100), server_default="", nullable=False),
        sa.Column("last_name", sa.String(length=100), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("phone"),
    )
    op.create_table(
        "webhook_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum("pending", "delivered", "failed", name="webhook_status"),
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_webhook_events_status"), "webhook_events", ["status"], unique=False)
    op.create_table(
        "admins",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("business_name", sa.String(length=200), nullable=True),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("format", sa.Enum("individual", "group", name="booking_format"), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("capacity >= 1", name="ck_admins_capacity_positive"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_table(
        "slots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("admin_id", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("booked_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "booked_count >= 0 AND booked_count <= capacity", name="ck_slots_booked_count"
        ),
        sa.ForeignKeyConstraint(["admin_id"], ["admins.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("admin_id", "starts_at", name="uq_slots_admin_starts_at"),
    )
    op.create_table(
        "working_hours",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("admin_id", sa.Integer(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.CheckConstraint("end_time > start_time", name="ck_working_hours_interval"),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_working_hours_weekday"),
        sa.ForeignKeyConstraint(["admin_id"], ["admins.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("admin_id", "weekday", name="uq_working_hours_admin_weekday"),
    )
    op.create_table(
        "bookings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slot_id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.Enum("active", "cancelled", name="booking_status"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["client_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["slot_id"], ["slots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_bookings_client_id"), "bookings", ["client_id"], unique=False)
    op.create_index(op.f("ix_bookings_slot_id"), "bookings", ["slot_id"], unique=False)
    op.create_index(
        "uq_bookings_active_client_slot",
        "bookings",
        ["slot_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(
        "uq_bookings_active_client_slot",
        table_name="bookings",
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_index(op.f("ix_bookings_slot_id"), table_name="bookings")
    op.drop_index(op.f("ix_bookings_client_id"), table_name="bookings")
    op.drop_table("bookings")
    op.drop_table("working_hours")
    op.drop_table("slots")
    op.drop_table("admins")
    op.drop_index(op.f("ix_webhook_events_status"), table_name="webhook_events")
    op.drop_table("webhook_events")
    op.drop_table("users")
    # Типы ENUM Alembic сам не удаляет.
    for enum_name in ("booking_status", "booking_format", "webhook_status"):
        sa.Enum(name=enum_name).drop(op.get_bind(), checkfirst=True)
    # ### end Alembic commands ###
```

## Как проверить

Команды запускаются из корня проекта. Если compose лежит в `docker/`, добавьте
`-f docker/docker-compose.yml` к командам `docker compose`.

### 1. Миграции применяются и откатываются

```bash
alembic upgrade head && alembic downgrade base && alembic upgrade head
alembic current                                   # 0001 (head)
```

Именно цикл «вверх → вниз → вверх» ловит забытое удаление `ENUM`: одиночный `upgrade` на чистой
базе пройдёт и без него.

### 2. Модели совпадают с миграцией

```bash
alembic check                # No new upgrade operations detected.
```

Если поменяли модель и забыли сгенерировать миграцию, команда это покажет.

### 3. Таблицы и индексы на месте

```bash
docker compose exec postgres psql -U app -d booking -c '\dt' -c '\d bookings' -c '\d slots'
```

Ожидается 6 таблиц и `alembic_version`, у `bookings` — индекс
`uq_bookings_active_client_slot ... WHERE status = 'active'`, у `slots` — проверка
`ck_slots_booked_count`.

### 4. Ограничения действительно срабатывают

Главная проверка. Скрипт работает в транзакции и в конце откатывается, в базе ничего не остаётся.
`ON_ERROR_ROLLBACK` нужен, чтобы ожидаемая ошибка не прерывала транзакцию и следующие проверки
выполнялись.

```bash
docker compose exec -T postgres psql -U app -d booking <<'EOF'
\set ON_ERROR_ROLLBACK on
BEGIN;
INSERT INTO users (phone) VALUES ('+79990000001'), ('+79990000002');
INSERT INTO admins (user_id, slug, timezone, format, capacity)
  VALUES ((SELECT id FROM users WHERE phone = '+79990000001'), 'test', 'Europe/Moscow', 'group', 2);
INSERT INTO slots (admin_id, starts_at, capacity, booked_count)
  VALUES ((SELECT id FROM admins WHERE slug = 'test'), '2030-01-07 10:00+03', 2, 1);
INSERT INTO bookings (slot_id, client_id, status)
  VALUES ((SELECT id FROM slots LIMIT 1), (SELECT id FROM users WHERE phone = '+79990000002'), 'active');
\echo '--- 1. повторная активная запись (ждём ошибку unique)'
INSERT INTO bookings (slot_id, client_id, status)
  VALUES ((SELECT id FROM slots LIMIT 1), (SELECT id FROM users WHERE phone = '+79990000002'), 'active');
\echo '--- 2. после отмены можно снова (ждём INSERT 0 1)'
UPDATE bookings SET status = 'cancelled';
INSERT INTO bookings (slot_id, client_id, status)
  VALUES ((SELECT id FROM slots LIMIT 1), (SELECT id FROM users WHERE phone = '+79990000002'), 'active');
\echo '--- 3. переполнение слота (ждём ошибку ck_slots_booked_count)'
UPDATE slots SET booked_count = 3;
\echo '--- 4. дубль телефона (ждём ошибку unique)'
INSERT INTO users (phone) VALUES ('+79990000001');
\echo '--- 5. конец раньше начала (ждём ошибку ck_working_hours_interval)'
INSERT INTO working_hours (admin_id, weekday, start_time, end_time)
  VALUES ((SELECT id FROM admins WHERE slug = 'test'), 0, '18:00', '09:00');
ROLLBACK;
EOF
```

| Проверка | Ожидаемый результат |
|---|---|
| Повторная активная запись на тот же слот | ошибка `uq_bookings_active_client_slot` |
| Запись после отмены | `INSERT 0 1` |
| `booked_count` больше `capacity` | ошибка `ck_slots_booked_count` |
| Повтор телефона | ошибка `users_phone_key` |
| Конец рабочего дня раньше начала | ошибка `ck_working_hours_interval` |

## Частые ошибки на этом шаге

| Симптом | Причина | Решение |
|---|---|---|
| `ModuleNotFoundError: No module named 'app'` при запуске `alembic` | Alembic не видит корень проекта | `prepend_sys_path = .` в `alembic.ini` |
| `type "webhook_status" already exists` при `upgrade` после `downgrade` | автогенерация не удаляет `ENUM` при откате | ручная правка `downgrade()` и `DROP TYPE` в базе (см. выше) |
| `alembic check` находит изменения сразу после генерации | модели поменяли после генерации миграции | сгенерировать новую миграцию, а не править старую, если она уже применена где-то ещё |
| `could not read from input file: Is a directory` в логах postgres | неверный путь к `postgres-init.sql` в compose, Docker создал вместо файла папку | исправить путь, удалить созданную папку, `docker compose down -v` ([глава 02](02-docker.md)) |

**Готово, когда:**

- цикл `upgrade head → downgrade base → upgrade head` проходит без ошибок;
- `alembic check` не находит расхождений;
- все пять проверок ограничений дают ожидаемый результат.

← [Шаг 2](02-docker.md) · [Шаг 4 →](04-auth.md)
