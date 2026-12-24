from datetime import datetime, timedelta

from tests.helpers import EVERY_DAY_9_TO_18, MOSCOW


async def test_register_and_get_link(make_admin):
    client, slug = await make_admin()
    response = await client.get("/api/admin/schedule")
    data = response.json()
    assert data["link"].endswith(f"/b/{slug}")
    assert data["is_configured"] is True
    assert len(data["working_hours"]) == 7


async def test_register_twice_conflicts(make_admin):
    client, _ = await make_admin()
    response = await client.post(
        "/api/admin/register", json={"first_name": "Анна", "last_name": "Смирнова"}
    )
    assert response.status_code == 409


async def test_schedule_can_be_replaced(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={
            "format": "group",
            "capacity": 4,
            "working_hours": [{"weekday": 0, "start": "10:00", "end": "12:00"}],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["working_hours"] == [
        {"weekday": 0, "start": "10:00:00", "end": "12:00:00"}
    ]


async def test_group_requires_capacity_of_two(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={"format": "group", "capacity": 1, "working_hours": EVERY_DAY_9_TO_18},
    )
    assert response.status_code == 422


async def test_individual_capacity_is_forced_to_one(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={"format": "individual", "capacity": 10, "working_hours": EVERY_DAY_9_TO_18},
    )
    assert response.json()["capacity"] == 1


async def test_non_whole_hours_rejected(make_admin):
    client, _ = await make_admin()
    response = await client.put(
        "/api/admin/schedule",
        json={
            "format": "individual",
            "working_hours": [{"weekday": 0, "start": "09:30", "end": "18:00"}],
        },
    )
    assert response.status_code == 422


async def test_slots_follow_schedule(make_admin, make_client):
    _, slug = await make_admin()
    anonymous = await make_client()
    tomorrow = (datetime.now(MOSCOW) + timedelta(days=1)).date()
    response = await anonymous.get(
        f"/api/public/{slug}/slots", params={"from": str(tomorrow), "to": str(tomorrow)}
    )
    slots = response.json()
    hours = [datetime.fromisoformat(s["starts_at"]).astimezone(MOSCOW).hour for s in slots]
    assert hours == list(range(9, 18))  # 9:00 … 17:00, последний слот заканчивается в 18:00
    assert all(s["free"] == 1 for s in slots)


async def test_slots_never_in_the_past(make_admin, make_client):
    _, slug = await make_admin()
    anonymous = await make_client()
    slots = (await anonymous.get(f"/api/public/{slug}/slots")).json()
    now = datetime.now(MOSCOW)
    assert slots and all(datetime.fromisoformat(s["starts_at"]) > now for s in slots)
