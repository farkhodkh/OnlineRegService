"""Регистрация администратора и сохранение расписания."""

import secrets

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Conflict
from app.models import Admin, User, WorkingHours
from app.schemas.admin import AdminRegisterIn, ScheduleIn


async def generate_slug(session: AsyncSession) -> str:
    """Короткий случайный идентификатор календаря: его трудно угадать перебором."""
    while True:
        slug = secrets.token_urlsafe(6)
        if not await session.scalar(select(Admin.id).where(Admin.slug == slug)):
            return slug


async def register_admin(session: AsyncSession, user: User, data: AdminRegisterIn) -> Admin:
    if await session.scalar(select(Admin.id).where(Admin.user_id == user.id)):
        raise Conflict("Вы уже зарегистрированы как администратор")
    user.first_name = data.first_name
    user.last_name = data.last_name
    admin = Admin(
        user=user,
        business_name=data.business_name,
        slug=await generate_slug(session),
        working_hours=[],
    )
    session.add(admin)
    await session.commit()
    return admin


async def save_schedule(session: AsyncSession, admin: Admin, data: ScheduleIn) -> Admin:
    """Полностью заменяет рабочие часы. Уже созданные слоты и записи не трогаем."""
    admin.timezone = data.timezone
    admin.format = data.format
    admin.capacity = data.capacity
    # Сначала удаляем старые часы отдельным запросом, иначе вставка того же дня недели
    # нарушит уникальность (admin_id, weekday) раньше, чем ORM удалит старую строку.
    await session.execute(delete(WorkingHours).where(WorkingHours.admin_id == admin.id))
    session.add_all(
        WorkingHours(admin_id=admin.id, weekday=wh.weekday, start_time=wh.start, end_time=wh.end)
        for wh in data.working_hours
    )
    await session.commit()
    await session.refresh(admin, ["working_hours"])
    return admin
