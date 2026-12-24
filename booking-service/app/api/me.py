from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_user
from app.models import User
from app.schemas.booking import BookingOut
from app.services import webhooks
from app.services.my_bookings import cancel_booking, list_client_bookings

router = APIRouter(prefix="/api/me", tags=["Личный кабинет"])


@router.get("/bookings", response_model=list[BookingOut], summary="Мои записи")
async def my_bookings(
    user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
) -> list[BookingOut]:
    return [BookingOut.from_booking(b) for b in await list_client_bookings(session, user)]


@router.post("/bookings/{booking_id}/cancel", response_model=BookingOut, summary="Отменить запись")
async def cancel(
    booking_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> BookingOut:
    booking, event_id = await cancel_booking(session, user, booking_id)
    await webhooks.enqueue_delivery(event_id)
    return BookingOut.from_booking(booking)
