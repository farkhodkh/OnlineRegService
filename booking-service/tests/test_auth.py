async def test_wrong_code_is_rejected(make_client):
    client = await make_client()
    await client.post("/api/auth/code", json={"phone": "+79991230001"})
    response = await client.post("/api/auth/verify", json={"phone": "+79991230001", "code": "1234"})
    assert response.status_code == 400


async def test_phone_formats_resolve_to_same_user(make_client):
    client = await make_client()
    users = []
    for phone in ["8 (999) 123-00-01", "+7 999 123 00 01"]:
        await client.post("/api/auth/code", json={"phone": phone})
        response = await client.post("/api/auth/verify", json={"phone": phone, "code": "0000"})
        assert response.status_code == 200, response.text
        users.append(response.json()["user"])
    assert users[0]["id"] == users[1]["id"]
    assert users[0]["phone"] == "+79991230001"


async def test_invalid_phone_is_rejected(make_client):
    client = await make_client()
    response = await client.post("/api/auth/code", json={"phone": "12345"})
    assert response.status_code == 422


async def test_too_many_attempts(make_client):
    client = await make_client()
    await client.post("/api/auth/code", json={"phone": "+79991230002"})
    for _ in range(5):
        await client.post("/api/auth/verify", json={"phone": "+79991230002", "code": "9999"})
    response = await client.post("/api/auth/verify", json={"phone": "+79991230002", "code": "0000"})
    assert response.status_code == 429


async def test_protected_endpoint_requires_login(make_client):
    client = await make_client()
    response = await client.get("/api/me/bookings")
    assert response.status_code == 401
