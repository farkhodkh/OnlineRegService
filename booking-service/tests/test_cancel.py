import asyncio

from tests.helpers import tomorrow_at


async def test_cancel_frees_the_place(make_admin, make_customer):
    _, slug = await make_admin()
    first = await make_customer("+79994440001")
    second = await make_customer("+79994440002")
    slot = tomorrow_at(10)

    booking = (await first.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    assert (
        await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 409

    response = await first.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    assert (
        await second.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201


async def test_client_can_rebook_after_cancel(make_admin, make_customer):
    _, slug = await make_admin()
    client = await make_customer("+79994440003")
    slot = tomorrow_at(11)
    booking = (await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    await client.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert (
        await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})
    ).status_code == 201


async def test_cannot_cancel_foreign_booking(make_admin, make_customer):
    _, slug = await make_admin()
    owner = await make_customer("+79994440004")
    stranger = await make_customer("+79994440005")
    booking = (
        await owner.post(f"/api/public/{slug}/bookings", json={"starts_at": tomorrow_at(12)})
    ).json()
    response = await stranger.post(f"/api/me/bookings/{booking['id']}/cancel")
    assert response.status_code == 404


async def test_parallel_double_cancel_frees_place_once(make_admin, make_customer):
    _, slug = await make_admin(fmt="group", capacity=2)
    client = await make_customer("+79994440006")
    other = await make_customer("+79994440007")
    slot = tomorrow_at(13)
    booking = (await client.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})).json()
    await other.post(f"/api/public/{slug}/bookings", json={"starts_at": slot})

    responses = await asyncio.gather(
        *(client.post(f"/api/me/bookings/{booking['id']}/cancel") for _ in range(5))
    )
    assert sorted(r.status_code for r in responses) == [200, 409, 409, 409, 409]
    slots = (await client.get(f"/api/public/{slug}/slots")).json()
    target = next(s for s in slots if s["starts_at"] == booking["starts_at"])
    assert target["free"] == 1  # освободилось одно место, а не пять


async def test_client_sees_bookings_to_different_admins(make_admin, make_customer):
    _, slug_a = await make_admin(phone="+79995550001")
    _, slug_b = await make_admin(phone="+79995550002")
    client = await make_customer("+79994440008")
    await client.post(f"/api/public/{slug_a}/bookings", json={"starts_at": tomorrow_at(10)})
    await client.post(f"/api/public/{slug_b}/bookings", json={"starts_at": tomorrow_at(14)})

    bookings = (await client.get("/api/me/bookings")).json()
    assert {b["admin_slug"] for b in bookings} == {slug_a, slug_b}
