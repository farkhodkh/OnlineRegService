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
