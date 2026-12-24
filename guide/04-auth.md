# Шаг 4. Авторизация по телефону (≈1 ч, главы 02, 06)

## Как устроено

1. `POST /api/auth/code {phone}` — номер нормализуется к E.164, код кладётся в Redis на 5 минут.
2. `POST /api/auth/verify {phone, code, first_name?, last_name?}` — код проверяется (не больше 5 попыток),
   пользователь создаётся, если его ещё нет, выдаётся JWT.
3. Токен приходит и в httpOnly-cookie (для браузера), и в теле ответа (для Swagger и тестов).
   Сервер принимает оба варианта.

Отдельной «регистрации клиента» нет: клиент — это пользователь, который вошёл по номеру. Имя и фамилию
он передаёт в `verify` при первой записи.

## Тестовый код 0000

Генерация кода спрятана за флагом `OTP_TEST_MODE`, а отправка — за интерфейсом `OtpSender`. Сейчас
реализация одна, `LogOtpSender`: код пишется в лог. Реальный SMS-провайдер позже добавится новым
классом, без переписывания логики.

## Файлы

#### `app/services/phone.py`

```python
"""Нормализация телефонных номеров к формату E.164."""

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat


def normalize_phone(raw: str, default_region: str = "RU") -> str:
    """'8 (999) 000-00-01' и '+7 999 000 00 01' → '+79990000001'."""
    try:
        number = phonenumbers.parse(raw, default_region)
    except NumberParseException as exc:
        raise ValueError("Некорректный номер телефона") from exc
    if not phonenumbers.is_valid_number(number):
        raise ValueError("Некорректный номер телефона")
    return phonenumbers.format_number(number, PhoneNumberFormat.E164)
```

#### `app/services/otp.py`

```python
"""Одноразовые коды подтверждения телефона. Хранятся в Redis с ограниченным сроком жизни."""

import logging
import secrets
from typing import Protocol

from redis.asyncio import Redis

from app.config import settings

logger = logging.getLogger(__name__)

TEST_CODE = "0000"


class TooManyAttempts(Exception):
    pass


class OtpSender(Protocol):
    async def send(self, phone: str, code: str) -> None: ...


class LogOtpSender:
    """Тестовый отправитель: вместо SMS пишет код в лог. Реальный провайдер подключается здесь."""

    async def send(self, phone: str, code: str) -> None:
        logger.info("Код подтверждения для %s: %s", phone, code)


class OtpService:
    def __init__(self, redis: Redis, sender: OtpSender | None = None) -> None:
        self.redis = redis
        self.sender = sender or LogOtpSender()

    @staticmethod
    def _keys(phone: str) -> tuple[str, str]:
        return f"otp:code:{phone}", f"otp:attempts:{phone}"

    @staticmethod
    def _generate() -> str:
        if settings.otp_test_mode:
            return TEST_CODE
        return f"{secrets.randbelow(10_000):04d}"

    async def request_code(self, phone: str) -> None:
        code_key, attempts_key = self._keys(phone)
        code = self._generate()
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(code_key, code, ex=settings.otp_ttl_seconds)
            pipe.delete(attempts_key)
            await pipe.execute()
        await self.sender.send(phone, code)

    async def verify(self, phone: str, code: str) -> bool:
        code_key, attempts_key = self._keys(phone)
        attempts = await self.redis.incr(attempts_key)
        if attempts == 1:
            await self.redis.expire(attempts_key, settings.otp_ttl_seconds)
        if attempts > settings.otp_max_attempts:
            raise TooManyAttempts
        stored = await self.redis.get(code_key)
        if stored is None or not secrets.compare_digest(stored, code):
            return False
        await self.redis.delete(code_key, attempts_key)  # код одноразовый
        return True
```

Ключи Redis: `otp:code:{phone}` (код, TTL 300 с) и `otp:attempts:{phone}` (счётчик попыток).
`secrets.compare_digest` сравнивает строки за постоянное время, чтобы код нельзя было подобрать по
времени ответа.

#### `app/security.py`

```python
"""JWT-токены доступа."""

from datetime import UTC, datetime, timedelta

import jwt

from app.config import settings

ALGORITHM = "HS256"


def create_access_token(user_id: int) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(hours=settings.jwt_ttl_hours),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def decode_access_token(token: str) -> int | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
        return int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
```

PyJWT 2.10+ требует, чтобы `sub` был строкой, поэтому `str(user_id)`.

#### `app/deps.py`

```python
"""Общие зависимости FastAPI: текущий пользователь, администратор, сервис кодов."""

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Admin, User
from app.redis_client import get_redis
from app.security import decode_access_token
from app.services.otp import OtpService

COOKIE_NAME = "access_token"

# Токен принимается из cookie (браузер) или из заголовка Authorization (Swagger, тесты).
bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> User:
    token = credentials.credentials if credentials else request.cookies.get(COOKIE_NAME)
    user_id = decode_access_token(token) if token else None
    user = await session.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Требуется вход по номеру телефона")
    return user


async def get_current_admin(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Admin:
    admin = await session.scalar(select(Admin).where(Admin.user_id == user.id))
    if admin is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Сначала зарегистрируйтесь как администратор"
        )
    return admin


def get_otp_service(redis: Redis = Depends(get_redis)) -> OtpService:
    return OtpService(redis)
```

FastAPI кэширует зависимости в пределах запроса: `get_current_user` и сам эндпоинт получают **одну и ту
же** сессию `get_session`. Поэтому изменения объекта `user` в эндпоинте сохраняются его `commit()`.

#### `app/schemas/auth.py`

```python
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.phone import normalize_phone


class PhoneIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    phone: str = Field(examples=["+7 999 000-00-01"])

    @field_validator("phone")
    @classmethod
    def _normalize(cls, value: str) -> str:
        return normalize_phone(value)


class VerifyIn(PhoneIn):
    code: str = Field(pattern=r"^\d{4}$", examples=["0000"])
    # Имя и фамилию передаёт клиент при записи; при обычном входе их можно не указывать.
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    phone: str
    first_name: str
    last_name: str


class AuthOut(BaseModel):
    user: UserOut
    access_token: str
    token_type: str = "bearer"


class MeOut(BaseModel):
    user: UserOut
    admin_slug: str | None  # None — пользователь не зарегистрирован как администратор
```

#### `app/api/auth.py`

```python
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_session
from app.deps import COOKIE_NAME, get_current_user, get_otp_service
from app.models import Admin, User
from app.schemas.auth import AuthOut, MeOut, PhoneIn, UserOut, VerifyIn
from app.security import create_access_token
from app.services.otp import OtpService, TooManyAttempts

router = APIRouter(prefix="/api/auth", tags=["Авторизация"])


@router.post("/code", status_code=204, summary="Отправить код подтверждения")
async def request_code(data: PhoneIn, otp: OtpService = Depends(get_otp_service)) -> Response:
    await otp.request_code(data.phone)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/verify", response_model=AuthOut, summary="Проверить код и войти")
async def verify_code(
    data: VerifyIn,
    response: Response,
    session: AsyncSession = Depends(get_session),
    otp: OtpService = Depends(get_otp_service),
) -> AuthOut:
    try:
        ok = await otp.verify(data.phone, data.code)
    except TooManyAttempts:
        raise HTTPException(429, "Слишком много попыток. Запросите новый код") from None
    if not ok:
        raise HTTPException(400, "Неверный или просроченный код")

    user = await session.scalar(select(User).where(User.phone == data.phone))
    if user is None:
        user = User(
            phone=data.phone, first_name=data.first_name or "", last_name=data.last_name or ""
        )
        session.add(user)
    else:
        user.first_name = data.first_name or user.first_name
        user.last_name = data.last_name or user.last_name
    try:
        await session.commit()
    except IntegrityError:  # тот же номер только что зарегистрировал параллельный запрос
        await session.rollback()
        user = await session.scalar(select(User).where(User.phone == data.phone))

    token = create_access_token(user.id)
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.jwt_ttl_hours * 3600,
    )
    return AuthOut(user=UserOut.model_validate(user), access_token=token)


@router.post("/logout", status_code=204, summary="Выйти")
async def logout() -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(COOKIE_NAME)
    return response


@router.get("/me", response_model=MeOut, summary="Текущий пользователь")
async def me(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> MeOut:
    slug = await session.scalar(select(Admin.slug).where(Admin.user_id == user.id))
    return MeOut(user=UserOut.model_validate(user), admin_slug=slug)
```

## Как запустить для проверки

### 1. Промежуточный `app/main.py`

Минимальный `main.py` из [главы 02](02-docker.md) содержит только `/health`, эндпоинтов `/api/auth/*`
в нём нет. Подключите роутер авторизации. Файл должен лежать **в `app/`**, а не в корне проекта:
`Dockerfile` и команда запуска ищут приложение как `app.main:app`. Если раньше вы создали `main.py`
в корне, удалите его.

```python
"""Точка входа FastAPI. Роутеры остальных глав подключаются по мере готовности."""
import logging

from fastapi import FastAPI

from app.api import auth

logging.basicConfig(level=logging.INFO)  # чтобы видеть в логе «Код подтверждения для …»

app = FastAPI(
    title="Онлайн-запись",
    description="Тестовый код подтверждения — 0000.",
)

app.include_router(auth.router)


@app.get("/health", tags=["Служебное"])
async def health() -> dict[str, str]:
    return {"status": "ok"}
```

Полная версия `app/main.py` — в [главе 10](10-ui.md).

### 2. Запуск

Postgres и Redis работают в Docker, миграции применены ([глава 03](03-data-model.md)). API запускаем
локально из корня проекта:

```bash
docker compose up -d postgres redis      # если compose в docker/: добавьте -f docker/docker-compose.yml
source .venv/bin/activate
uvicorn app.main:app --reload
```

Если `.env` пустой, действуют значения по умолчанию из `config.py`: `localhost:5432/booking`
и `localhost:6379`. Именно туда `docker compose` пробрасывает порты.

## Как проверить

### В браузере

Откройте http://localhost:8000/docs.

1. Выполните `POST /api/auth/code` с телефоном `8 999 123-45-67`.
2. Выполните `POST /api/auth/verify` с кодом `0000` и скопируйте `access_token` из ответа.
3. Нажмите кнопку **Authorize** вверху страницы, вставьте токен и выполните `GET /api/auth/me`.

### Через curl

Запросить код (204):

```bash
curl -i -X POST localhost:8000/api/auth/code -H 'Content-Type: application/json' -d '{"phone":"8 999 123-45-67"}'
```

Войти (200, в ответе токен и `phone: "+79991234567"`):

```bash
curl -X POST localhost:8000/api/auth/verify -H 'Content-Type: application/json' -d '{"phone":"+7 999 123 45 67","code":"0000"}'
```

Текущий пользователь по токену (200):

```bash
curl localhost:8000/api/auth/me -H "Authorization: Bearer <токен из ответа>"
```

Без токена (401):

```bash
curl -i localhost:8000/api/auth/me
```

### Что проверить

| Проверка | Как | Ожидание |
|---|---|---|
| Номер нормализуется | `code` с `8 999 123-45-67`, затем `verify` с `+7 999 123 45 67` | 200, `phone: "+79991234567"` |
| Неверный номер | `code` с `12345` | 422 |
| Неверный код | `verify` с `1111` | 400 |
| Лимит попыток | 5 раз неверный код, затем `0000` | 429 |
| Код лежит в Redis | `docker compose exec redis redis-cli keys 'otp:*'` после `code` | `otp:code:+79991234567` |
| Код одноразовый | повторить `verify` с тем же `0000` | 400 |
| Код пишется в лог | окно с `uvicorn` | `Код подтверждения для +79991234567: 0000` |
| Без токена | `GET /api/auth/me` без заголовка и cookie | 401 |

> **Почему в Swagger `/me` отвечает 200 и без кнопки Authorize.** После `verify` браузер сохранил
> httpOnly-cookie с токеном и отправляет её сам. Это нормальное поведение. Чтобы проверить ответ 401,
> используйте curl или режим инкогнито.

## Частые ошибки на этом шаге

| Симптом | Причина | Решение |
|---|---|---|
| В Swagger нет эндпоинтов `/api/auth/*` | запущен минимальный `main.py` из главы 02 без роутера | промежуточный `app/main.py` (см. выше) |
| `Error loading ASGI app. Could not import module "app.main"` | `main.py` лежит в корне, а не в `app/` | перенести в `app/main.py` |
| `redis.exceptions.ConnectionError` на `/api/auth/code` | не запущен Redis | `docker compose up -d redis` |
| `relation "users" does not exist` на `verify` | не применены миграции | `alembic upgrade head` |
| 429 сразу при правильном коде | исчерпан лимит попыток на этот номер | запросить новый код: `code` сбрасывает счётчик |
| `InsecureKeyLengthWarning` в логе | `JWT_SECRET` короче 32 байт | задать секрет подлиннее в `.env` |

**Готово, когда** вход по номеру с кодом `0000` выдаёт cookie и токен, а все проверки из таблицы дают
ожидаемый результат.

← [Шаг 3](03-data-model.md) · [Шаг 5 →](05-schedule.md)
