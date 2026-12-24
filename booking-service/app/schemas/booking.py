from datetime import datetime

from pydantic import AwareDatetime, BaseModel, Field

from app.models import Booking, BookingFormat, BookingStatus
from app.services.slots import SLOT_DURATION


class BookingIn(BaseModel):
    # Время обязательно с часовым поясом: «10:00» без пояса неоднозначно.
    starts_at: AwareDatetime = Field(examples=["2026-12-26T10:00:00+03:00"])


class BookingOut(BaseModel):
    id: int
    status: BookingStatus
    starts_at: datetime
    ends_at: datetime
    admin_slug: str
    title: str
    admin_name: str
    format: BookingFormat
    timezone: str
    created_at: datetime
    cancelled_at: datetime | None

    @classmethod
    def from_booking(cls, booking: Booking) -> "BookingOut":
        admin = booking.slot.admin
        return cls(
            id=booking.id,
            status=booking.status,
            starts_at=booking.slot.starts_at,
            ends_at=booking.slot.starts_at + SLOT_DURATION,
            admin_slug=admin.slug,
            title=admin.display_name,
            admin_name=admin.user.full_name,
            format=admin.format,
            timezone=admin.timezone,
            created_at=booking.created_at,
            cancelled_at=booking.cancelled_at,
        )
