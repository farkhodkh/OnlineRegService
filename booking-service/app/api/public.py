from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_user
from app.models import Admin, User
from app.schemas.booking import BookingIn, BookingOut
from app.schemas.public import PublicAdminOut, SlotOut
from app.services import webhooks
from app.services.bookings import create_booking
from app.services.slots import list_slots

router = APIRouter(prefix="/api/public", tags=["Запись по ссылке"])


async def admin_by_slug(slug: str, session: AsyncSession = Depends(get_session)) -> Admin:
    admin = await session.scalar(select(Admin).where(Admin.slug == slug))
    if admin is None:
        raise HTTPException(404, "Календарь не найден")
    return admin


@router.get("/{slug}", response_model=PublicAdminOut, summary="Информация о календаре")
async def public_admin(admin: Admin = Depends(admin_by_slug)) -> PublicAdminOut:
    return PublicAdminOut.from_admin(admin)


@router.get("/{slug}/slots", response_model=list[SlotOut], summary="Свободное время")
async def public_slots(
    admin: Admin = Depends(admin_by_slug),
    session: AsyncSession = Depends(get_session),
    date_from: date | None = Query(None, alias="from", description="Дата начала, ГГГГ-ММ-ДД"),
    date_to: date | None = Query(None, alias="to", description="Дата конца включительно"),
) -> list[dict]:
    return await list_slots(session, admin, date_from, date_to)


@router.post("/{slug}/bookings", response_model=BookingOut, status_code=201, summary="Записаться")
async def book(
    data: BookingIn,
    admin: Admin = Depends(admin_by_slug),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> BookingOut:
    booking, event_id = await create_booking(session, admin, user, data.starts_at)
    await webhooks.enqueue_delivery(event_id)  # после коммита, вне транзакции
    return BookingOut.from_booking(booking)
