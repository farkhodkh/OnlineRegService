# Шаг 12. Демонстрация и сдача (≈1 ч)

## Демо-данные

Скрипт создаёт администратора с групповым расписанием, чтобы показать сервис за минуту. Повторный
запуск ничего не дублирует.

#### `scripts/seed.py`

```python
"""Демо-данные: администратор с групповым расписанием.

Запуск: docker compose exec api python -m scripts.seed
"""

import asyncio
from datetime import time

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal, engine
from app.models import Admin, BookingFormat, User, WorkingHours

DEMO_PHONE = "+79990000000"
DEMO_SLUG = "demo-yoga"


async def main() -> None:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.phone == DEMO_PHONE))
        if user is None:
            user = User(phone=DEMO_PHONE, first_name="Анна", last_name="Смирнова")
            session.add(user)
            await session.flush()
        if not await session.scalar(select(Admin.id).where(Admin.user_id == user.id)):
            session.add(
                Admin(
                    user_id=user.id,
                    business_name="Студия йоги «Баланс»",
                    slug=DEMO_SLUG,
                    timezone="Europe/Moscow",
                    format=BookingFormat.group,
                    capacity=5,
                    working_hours=[
                        WorkingHours(weekday=d, start_time=time(9), end_time=time(18))
                        for d in range(6)  # понедельник — суббота
                    ],
                )
            )
        await session.commit()
    await engine.dispose()
    print(f"Администратор: {DEMO_PHONE}, код 0000")
    print(f"Ссылка для записи: {settings.public_base_url}/b/{DEMO_SLUG}")


if __name__ == "__main__":
    asyncio.run(main())
```

```bash
docker compose exec api python -m scripts.seed
# Администратор: +79990000000, код 0000
# Ссылка для записи: http://localhost:8000/b/demo-yoga
```

## Доступ для проверяющего

- **Локально:** `docker compose up -d --build`.
- **По ссылке из интернета:** туннель до локального сервиса, например
  `cloudflared tunnel --url http://localhost:8000` или `ngrok http 8000`. Укажите выданный адрес
  в `PUBLIC_BASE_URL`, иначе ссылка в кабинете будет вести на localhost:
  `PUBLIC_BASE_URL=https://xxx.trycloudflare.com docker compose up -d api`.
- **Деплой:** VPS с Docker, Render или Railway. Задайте свой `JWT_SECRET` и `COOKIE_SECURE=true`.

## README проекта

#### `README.md`

````markdown
# Онлайн-запись

Прототип сервиса онлайн-записи для сервисного бизнеса: администратор регистрируется по телефону,
настраивает расписание и получает ссылку; клиенты записываются по ссылке и управляют записями
в личном кабинете. При создании и отмене записи внешняя система получает вебхук.

## Запуск

Нужен Docker.

```bash
docker compose up -d --build
docker compose exec api python -m scripts.seed   # демо-администратор (необязательно)
```

| Адрес | Что там |
|---|---|
| http://localhost:8000/admin | кабинет администратора: вход, регистрация, расписание, ссылка |
| http://localhost:8000/b/demo-yoga | страница записи демо-администратора |
| http://localhost:8000/me | личный кабинет клиента |
| http://localhost:8000/docs | Swagger UI |
| http://localhost:9000 | имитация внешней системы: полученные вебхуки |

Код подтверждения для любого номера — **0000**. Демо-администратор: `+7 999 000-00-00`.

## Сценарий демонстрации

1. `/admin` → номер телефона → код `0000` → имя, фамилия, название бизнеса.
2. Выбрать формат (индивидуальный или групповой с лимитом), рабочие дни и часы → «Сохранить и получить ссылку».
3. Открыть ссылку в другом браузере (или в режиме инкогнито) → выбрать день и время → имя, фамилия, телефон → код `0000`.
4. На http://localhost:9000 появится событие `booking.created`.
5. `/me` → «Отменить» → место снова свободно, приходит `booking.cancelled`.

Чтобы показать повторные попытки доставки, запустите мок со сбоями:
`MOCK_FAIL_RATE=0.7 docker compose up -d webhook-mock` и смотрите `docker compose logs -f worker`.

## Тесты

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
docker compose up -d postgres redis
pytest
```

## Стек

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 (async) + asyncpg, PostgreSQL, Alembic,
Redis, Celery, Jinja2, Docker Compose.

## Ключевые решения

- **Лимит участников** соблюдается условным `UPDATE … WHERE booked_count < capacity` в одной транзакции:
  база сама сериализует параллельные запросы (тест на 10 одновременных записей в группу на 3 места).
- **Повторная запись** после отмены разрешена благодаря частичному уникальному индексу
  `(slot_id, client_id) WHERE status = 'active'`.
- **Вебхуки** — паттерн outbox: событие пишется в той же транзакции, что и запись, а доставляет его
  Celery с повторами и подписью HMAC-SHA256. Сбой внешней системы не мешает записи.
- **Слоты** не хранятся заранее: они вычисляются из правил расписания, а строка в `slots`
  появляется при первой записи.

## ИИ и затраченное время

См. [AI_USAGE.md](AI_USAGE.md).
````

## Шаблон отчёта об ИИ и времени

Заполняйте по ходу работы, а не в конце.

#### `AI_USAGE.md`

```markdown
# Использование ИИ и затраченное время

## Инструменты

| Инструмент | Для чего |
|---|---|
| _например, Claude Code_ | _каркас проекта, модели, тесты, вёрстка_ |
| _…_ | _…_ |

## Что проверялось вручную

- _например: тест на гонку, сценарий в браузере, доставка вебхука_

## Время

| Этап | Часы |
|---|---|
| Подготовка и инфраструктура | |
| Модель данных | |
| Авторизация | |
| Расписание и слоты | |
| Бронирование и отмена | |
| Вебхуки | |
| Интерфейс | |
| Тесты | |
| Демонстрация и документация | |
| **Итого** | |
```

## Чек-лист результата (из задачи)

- [ ] исходный код
- [ ] работающий прототип для демонстрации
- [ ] краткая инструкция по запуску (README)
- [ ] использованные инструменты ИИ и фактически затраченное время (AI_USAGE.md)

## Финальная проверка перед сдачей

```bash
docker compose down -v && docker compose up -d --build    # с чистой базой
docker compose ps                                          # все 5 сервисов running
docker compose exec api python -m scripts.seed
pytest
```

← [Шаг 11](11-tests.md) · [Ошибки →](13-pitfalls.md)
