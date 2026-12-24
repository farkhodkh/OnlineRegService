# Шаг 1. Подготовка репозитория (≈20 мин)

## Что сделать

1. Создайте папку проекта, git-репозиторий и виртуальное окружение:
   ```bash
   mkdir booking-service && cd booking-service && git init
   python3.12 -m venv .venv && source .venv/bin/activate
   ```
2. Создайте структуру каталогов и пустые `__init__.py`:
   ```bash
   mkdir -p app/api app/services app/schemas app/web/templates app/web/static \
            migrations/versions webhook_mock scripts tests docker
   touch app/__init__.py app/api/__init__.py app/services/__init__.py app/schemas/__init__.py \
         webhook_mock/__init__.py scripts/__init__.py tests/__init__.py
   ```
3. Добавьте файлы зависимостей и настроек инструментов (ниже) и установите зависимости:
   ```bash
   pip install -r requirements-dev.txt
   ```
4. **Сразу начните вести учёт времени и файл `AI_USAGE.md`** (шаблон — в [главе 12](12-delivery.md)).
   Их требуют в результате, а восстановить задним числом точно не получится.

## Файлы

#### `requirements.txt`

```text
fastapi>=0.115
uvicorn[standard]>=0.32
pydantic>=2.9
pydantic-settings>=2.6
sqlalchemy[asyncio]>=2.0.36
asyncpg>=0.30
alembic>=1.14
redis>=5.2
celery[redis]>=5.4
packaging>=24  # нужен kombu для брокера Redis, сам не ставится
httpx>=0.28
pyjwt>=2.10
phonenumbers>=8.13
jinja2>=3.1
tzdata>=2024.2
```

Зачем некоторые пакеты:

- `phonenumbers` — нормализация номеров (`8 999…` и `+7 999…` → один пользователь);
- `tzdata` — база часовых поясов для `zoneinfo`; в slim-образе Docker её может не быть;
- `packaging` — без него воркер Celery падает при старте в чистом образе
  (`ModuleNotFoundError: No module named 'packaging'` из `kombu`). Эту ошибку ловит только запуск в Docker.

#### `requirements-dev.txt`

```text
-r requirements.txt
pytest>=8.3
pytest-asyncio>=0.24
ruff>=0.8
```

#### `pyproject.toml`

```toml
[project]
name = "booking-service"
version = "1.0.0"
requires-python = ">=3.12"

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "ASYNC"]
ignore = ["B008"]  # Depends(...) в аргументах по умолчанию — штатный приём FastAPI
```

#### `.gitignore`

```gitignore
.venv/
__pycache__/
*.pyc
.env
.pytest_cache/
.ruff_cache/
```

## Как проверить

```bash
ruff check .
python -c "import fastapi, sqlalchemy, celery; print('ok')"
```

**Готово, когда** зависимости ставятся без ошибок, а `ruff check .` проходит.

← [Обзор](00-overview.md) · [Шаг 2 →](02-docker.md)
