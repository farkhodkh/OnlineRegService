from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.deps import get_current_admin, get_current_user
from app.models import Admin, User
from app.schemas.admin import AdminBookingOut, AdminOut, AdminRegisterIn, ScheduleIn
from app.services.admins import register_admin, save_schedule
from app.services.my_bookings import list_admin_bookings

router = APIRouter(prefix="/api/admin", tags=["Администратор"])


@router.post("/register", response_model=AdminOut, status_code=201, summary="Регистрация")
async def register(
    data: AdminRegisterIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> AdminOut:
    admin = await register_admin(session, user, data)
    return AdminOut.from_admin(admin)


@router.get("/schedule", response_model=AdminOut, summary="Профиль и расписание")
async def get_schedule(admin: Admin = Depends(get_current_admin)) -> AdminOut:
    return AdminOut.from_admin(admin)


@router.put("/schedule", response_model=AdminOut, summary="Сохранить расписание")
async def update_schedule(
    data: ScheduleIn,
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
) -> AdminOut:
    admin = await save_schedule(session, admin, data)
    return AdminOut.from_admin(admin)


@router.get("/bookings", response_model=list[AdminBookingOut], summary="Ближайшие записи")
async def admin_bookings(
    admin: Admin = Depends(get_current_admin),
    session: AsyncSession = Depends(get_session),
) -> list[AdminBookingOut]:
    bookings = await list_admin_bookings(session, admin)
    return [AdminBookingOut.from_booking(b) for b in bookings]
