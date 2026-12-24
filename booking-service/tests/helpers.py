from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from httpx import AsyncClient

MOSCOW = ZoneInfo("Europe/Moscow")
EVERY_DAY_9_TO_18 = [{"weekday": d, "start": "09:00", "end": "18:00"} for d in range(7)]


def tomorrow_at(hour: int) -> str:
    """Начало слота завтра в указанный час по Москве, в ISO 8601 с поясом."""
    day = datetime.now(MOSCOW).date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, hour, tzinfo=MOSCOW).isoformat()


async def login(client: AsyncClient, phone: str, **names: str) -> dict:
    response = await client.post("/api/auth/code", json={"phone": phone})
    assert response.status_code == 204, response.text
    response = await client.post("/api/auth/verify", json={"phone": phone, "code": "0000", **names})
    assert response.status_code == 200, response.text
    data = response.json()
    client.headers["Authorization"] = f"Bearer {data['access_token']}"
    return data["user"]
