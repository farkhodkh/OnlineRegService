"""Имитация внешней системы: принимает вебхуки, проверяет подпись и показывает события.

Запуск: uvicorn webhook_mock.main:app --port 9000
"""

import hashlib
import hmac
import json
import os
import random
from collections import deque
from datetime import UTC, datetime
from html import escape

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

SECRET = os.getenv("WEBHOOK_SECRET", "webhook-secret")
FAIL_RATE = float(os.getenv("MOCK_FAIL_RATE", "0"))  # доля ответов 503, чтобы показать повторы

app = FastAPI(title="Webhook mock")
events: deque[dict] = deque(maxlen=200)
seen_ids: set[str] = set()


@app.post("/webhook")
async def receive(
    request: Request,
    x_signature: str = Header(),
    x_event_id: str = Header(),
    x_event_type: str = Header(default=""),
) -> dict:
    body = await request.body()
    expected = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_signature):
        raise HTTPException(401, "Неверная подпись")
    if random.random() < FAIL_RATE:
        raise HTTPException(503, "Имитация сбоя")

    duplicate = x_event_id in seen_ids  # повторная доставка того же события
    if not duplicate:
        seen_ids.add(x_event_id)
        events.appendleft(
            {
                "received_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "event_id": x_event_id,
                "event_type": x_event_type,
                "payload": json.loads(body),
            }
        )
    return {"ok": True, "duplicate": duplicate}


@app.get("/events")
async def list_events() -> list[dict]:
    return list(events)


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    rows = (
        "".join(
            f"<tr><td>{escape(e['received_at'])}</td><td>{escape(e['event_type'])}</td>"
            f"<td><pre>{escape(json.dumps(e['payload'], ensure_ascii=False, indent=2))}</pre>"
            "</td></tr>"
            for e in events
        )
        or '<tr><td colspan="3">Событий пока нет</td></tr>'
    )
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Webhook mock</title>
<style>
body{{font-family:system-ui,sans-serif;margin:2rem}}
table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #ddd;padding:.5rem;vertical-align:top;text-align:left}}
pre{{margin:0}}
</style>
</head><body><h1>Полученные вебхуки</h1><p>Страница обновляется каждые 5 секунд.</p>
<table><tr><th>Получено (UTC)</th><th>Событие</th><th>Данные</th></tr>{rows}</table>
</body></html>"""
