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
