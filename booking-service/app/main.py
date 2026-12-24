"""Точка входа FastAPI: API, HTML-страницы и статика."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import pages
from app.api import admin, auth, me, public
from app.errors import DomainError

logging.basicConfig(level=logging.INFO)

app = FastAPI(
    title="Онлайн-запись",
    version="1.0.0",
    description="Прототип сервиса онлайн-записи. Тестовый код подтверждения — 0000.",
)


@app.exception_handler(DomainError)
async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(public.router)
app.include_router(me.router)
app.include_router(pages.router)
app.mount("/static", StaticFiles(directory=pages.STATIC_DIR), name="static")


@app.get("/health", tags=["Служебное"])
async def health() -> dict[str, str]:
    return {"status": "ok"}
