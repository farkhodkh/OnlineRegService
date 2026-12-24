from datetime import datetime

from pydantic import BaseModel

from app.models import Admin, BookingFormat


class PublicAdminOut(BaseModel):
    slug: str
    title: str  # название бизнеса или имя администратора
    admin_name: str
    format: BookingFormat
    capacity: int
    timezone: str
    duration_minutes: int = 60

    @classmethod
    def from_admin(cls, admin: Admin) -> "PublicAdminOut":
        return cls(
            slug=admin.slug,
            title=admin.display_name,
            admin_name=admin.user.full_name,
            format=admin.format,
            capacity=admin.capacity,
            timezone=admin.timezone,
        )


class SlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime
    capacity: int
    free: int  # сколько мест ещё можно занять
