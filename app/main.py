import logging

from fastapi import FastAPI

from app.api import auth

logging.basicConfig(level=logging.INFO)  # чтобы видеть в логе «Код подтверждения для …»

app = FastAPI(
    title="Онлайн-запись",
    description="Тестовый код подтверждения — 0000.",
)

app.include_router(auth.router)


@app.get("/health", tags=["Служебное"])
async def health() -> dict[str, str]:
    return {"status": "ok"}