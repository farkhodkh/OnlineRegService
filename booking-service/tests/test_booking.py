import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import WebhookEvent
from tests.helpers import login, tomorrow_at


async def test_group_slot_never_overbooked(make_admin, make_client):
    """10 клиентов одновременно записываются в группу на 3 места: проходят ровно 3."""
    _, slug = await make_admin(fmt="group", capacity=3)
    clients = [await make_client() for _ in range(10)]
    for i, client in enumerate(clients):
        await login(client, f"+799922200{i:02d}", first_name="Клиент", last_name=str(i))

    slot = tomorrow_at(10)
    responses = await asyncio.gather(
        *(c.post(f"/api/public/{slug}/bookings", json={"starts_at": slot}) for c in clients)
    )
    codes = [r.status_code for r in responses]
    assert codes.count(201) == 3, codes
    assert codes.count(409) == 7, codes

    slots = (await clients[0].get(f"/api/public/{slug}/slots")).json()
    booked = next(
        s for s in slots if s["starts_at"] == responses[codes.index(201)].json()["starts_at"]
    )
    assert booked["free"] == 0


async def test_individual_slot_allows_one_client(make_admin, make_customer):
    _, slug = await make_admin()
    first = await make_customer("+79993330001")
    second = await make_customer("+79993330002")
    slot = tomorrow_at(11)
    assert (
        await first.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201
    response = await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    assert response.status_code == 409
    assert response.json()["detail"] == "На это время мест нет"


async def test_same_client_cannot_book_twice(make_admin, make_customer):
    _, slug = await make_admin(fmt="group", capacity=5)
    client = await make_customer("+79993330003")
    slot = tomorrow_at(12)
    assert (
        await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201
    response = await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    assert response.status_code == 409
    slots = (await client.get(f"/api/public/{slug}/slots")).json()
    assert any(s["free"] == 4 for s in slots)  # неудачная попытка не заняла место


async def test_time_outside_schedule_rejected(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79993330004")
    for slot in [tomorrow_at(20), tomorrow_at(10).replace(":00:00", ":30:00")]:
        response = await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
        assert response.status_code == 422, slot


async def test_past_time_rejected(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79993330005")
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": "2020-01-06T10:00:00+03:00"}
    )
    assert response.status_code == 422


async def test_booking_requires_name(make_admin, make_client):
    _, slug = await make_admin()
    client = await make_client("+79993330006")  # вошёл без имени и фамилии
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(10)}
    )
    assert response.status_code == 422


async def test_booking_creates_webhook_event(make_admin, make_customer, engine, enqueued):
    admin_client, slug = await make_admin()
    client = await make_customer("+79993330007", first_name="Мария", last_name="Иванова")
    response = await client.post(
        f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(15)}
    )
    assert response.status_code == 201

    async with async_sessionmaker(engine)() as session:
        events = (await session.scalars(select(WebhookEvent))).all()
    assert len(events) == 1
    event = events[0]
    assert enqueued == [event.id]
    assert event.event_type == "booking.created"
    assert event.payload["client"] == {
        "first_name": "Мария",
        "last_name": "Иванова",
        "phone": "+79993330007",
    }
    assert event.payload["booking"]["id"] == response.json()["id"]

    admin_bookings = (await admin_client.get("/api/admin/bookings")).json()
    assert [b["client_name"] for b in admin_bookings] == ["Мария Иванова"]
