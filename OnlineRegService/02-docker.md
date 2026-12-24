# Шаг 2. Инфраструктура в Docker (≈30 мин, глава 05)

`docker-compose.yml` с сервисами:

| Сервис | Назначение |
|---|---|
| `postgres` | основная база |
| `redis` | OTP-коды и брокер Celery |
| `api` | FastAPI |
| `worker` | Celery worker + beat |
| `webhook-mock` | имитация внешней системы |

- Нужны healthcheck у `postgres` и `redis`, `depends_on: condition: service_healthy`.
- Миграции прогоняются при старте `api`: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0`.
- Настройки (`DATABASE_URL`, `REDIS_URL`, `WEBHOOK_URL`, `WEBHOOK_SECRET`, `JWT_SECRET`, `OTP_TEST_MODE`) задаются через `.env` и читаются `pydantic-settings`. В репозиторий кладите `.env.example`.

**Готово, когда** `docker compose up` поднимает всё и `GET /health` отвечает 200.

← [Шаг 1](01-setup.md) · [Шаг 3 →](03-data-model.md)
