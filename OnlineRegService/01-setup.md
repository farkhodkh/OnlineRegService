# Шаг 1. Подготовка репозитория (≈20 мин)

1. Создайте репозиторий, `.venv`, `requirements.txt`.
   - Основные зависимости: `fastapi`, `uvicorn[standard]`, `pydantic-settings`, `sqlalchemy[asyncio]`, `asyncpg`, `alembic`, `redis`, `celery`, `httpx`, `pyjwt`, `phonenumbers`, `jinja2`.
   - Для разработки: `pytest`, `pytest-asyncio`, `ruff`.
2. Структура:
   ```
   app/
     main.py          # FastAPI app, роутеры
     config.py        # Settings (pydantic-settings)
     db.py            # engine, async session
     models.py        # SQLAlchemy
     schemas.py       # Pydantic
     services/        # auth, schedule, booking, webhooks
     api/             # auth.py, admin.py, public.py, me.py
     web/templates/   # Jinja2
     worker.py        # Celery
   webhook_mock/main.py
   migrations/
   tests/
   docker-compose.yml
   ```
3. **Сразу начните вести учёт времени и файл `AI_USAGE.md`.** Их требуют в результате, а восстановить задним числом точно не получится.

**Готово, когда** репозиторий создан, зависимости ставятся, `ruff check` проходит.

← [Обзор](00-overview.md) · [Шаг 2 →](02-docker.md)
