import json
import uuid

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import WebhookEvent, WebhookStatus
from app.services.webhooks import encode_payload, sign_payload
from app.worker import WebhookDeliveryError, deliver_event
from webhook_mock.main import app as mock_app


async def _create_event(engine) -> uuid.UUID:
    event_id = uuid.uuid4()
    async with async_sessionmaker(engine)() as session:
        session.add(
            WebhookEvent(
                id=event_id, event_type="booking.created", payload={"event_id": str(event_id)}
            )
        )
        await session.commit()
    return event_id


async def _load(engine, event_id) -> WebhookEvent:
    async with async_sessionmaker(engine)() as session:
        return await session.get(WebhookEvent, event_id)


async def test_delivery_is_signed_and_marked_delivered(engine):
    event_id = await _create_event(engine)
    received: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(200)

    status = await deliver_event(
        event_id, final_attempt=False, transport=httpx.MockTransport(handler)
    )
    assert status is WebhookStatus.delivered
    request = received[0]
    assert request.headers["X-Event-Id"] == str(event_id)
    assert request.headers["X-Signature"] == sign_payload(request.content)
    assert json.loads(request.content) == {"event_id": str(event_id)}

    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.delivered and event.attempts == 1

    # Повторный вызов (например, от периодической задачи) ничего не отправляет.
    assert (
        await deliver_event(event_id, final_attempt=False, transport=httpx.MockTransport(handler))
        is None
    )
    assert len(received) == 1


async def test_failed_delivery_stays_pending_until_last_attempt(engine):
    event_id = await _create_event(engine)
    transport = httpx.MockTransport(lambda request: httpx.Response(503))

    with pytest.raises(WebhookDeliveryError):
        await deliver_event(event_id, final_attempt=False, transport=transport)
    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.pending and event.attempts == 1
    assert "503" in event.last_error

    with pytest.raises(WebhookDeliveryError):
        await deliver_event(event_id, final_attempt=True, transport=transport)
    event = await _load(engine, event_id)
    assert event.status is WebhookStatus.failed and event.attempts == 2


async def test_mock_receiver_checks_signature_and_duplicates():
    body = encode_payload({"event_id": "e1"})
    headers = {
        "X-Event-Id": "e1",
        "X-Event-Type": "booking.created",
        "X-Signature": sign_payload(body),
    }
    async with AsyncClient(transport=ASGITransport(app=mock_app), base_url="http://mock") as client:
        first = await client.post("/webhook", content=body, headers=headers)
        second = await client.post("/webhook", content=body, headers=headers)
        forged = await client.post(
            "/webhook", content=body, headers={**headers, "X-Signature": "sha256=bad"}
        )
    assert first.json() == {"ok": True, "duplicate": False}
    assert second.json() == {"ok": True, "duplicate": True}
    assert forged.status_code == 401
