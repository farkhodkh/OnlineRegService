# Шаг 3. Модель данных и миграция (≈1,5 ч, глава 04)

| Таблица | Поля | Ограничения |
|---|---|---|
| `users` | id, phone, first_name, last_name, created_at | `phone` unique, формат E.164 |
| `admins` | id, user_id, business_name?, slug, timezone, format (`individual`/`group`), capacity | `user_id` unique, `slug` unique |
| `working_hours` | id, admin_id, weekday (0–6), start_time, end_time | check `end_time > start_time` |
| `slots` | id, admin_id, starts_at (timestamptz), capacity, booked_count | unique `(admin_id, starts_at)`, check `0 ≤ booked_count ≤ capacity` |
| `bookings` | id, slot_id, client_id, status (`active`/`cancelled`), created_at, cancelled_at | **частичный** unique `(slot_id, client_id) WHERE status='active'` |
| `webhook_events` | id (uuid), event_type, payload jsonb, status, attempts, last_error, created_at | — |

- Таблица `users` общая: один и тот же телефон может быть и у администратора, и у клиента.
- Частичный индекс нужен, чтобы после отмены можно было снова записаться на тот же слот.
- `capacity` копируется в слот при его создании. Если администратор потом сменит формат, уже существующие записи не сломаются.

**Готово, когда** `alembic upgrade head` создаёт все таблицы и ограничения на чистой базе.

← [Шаг 2](02-docker.md) · [Шаг 4 →](04-auth.md)
