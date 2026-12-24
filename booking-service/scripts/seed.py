"""Демо-данные: администратор с групповым расписанием.

Запуск: docker compose exec api python -m scripts.seed
"""

import asyncio
from datetime import time

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal, engine
from app.models import Admin, BookingFormat, User, WorkingHours

DEMO_PHONE = "+79990000000"
DEMO_SLUG = "demo-yoga"


async def main() -> None:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.phone == DEMO_PHONE))
        if user is None:
            user = User(phone=DEMO_PHONE, first_name="Анна", last_name="Смирнова")
            session.add(user)
            await session.flush()
        if not await session.scalar(select(Admin.id).where(Admin.user_id == user.id)):
            session.add(
                Admin(
                    user_id=user.id,
                    business_name="Студия йоги «Баланс»",
                    slug=DEMO_SLUG,
                    timezone="Europe/Moscow",
                    format=BookingFormat.group,
                    capacity=5,
                    working_hours=[
                        WorkingHours(weekday=d, start_time=time(9), end_time=time(18))
                        for d in range(6)  # понедельник — суббота
                    ],
                )
            )
        await session.commit()
    await engine.dispose()
    print(f"Администратор: {DEMO_PHONE}, код 0000")
    print(f"Ссылка для записи: {settings.public_base_url}/b/{DEMO_SLUG}")


if __name__ == "__main__":
    asyncio.run(main())
