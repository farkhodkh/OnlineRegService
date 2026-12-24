"""HTML-страницы. Вся логика — в API, страницы только вызывают его из JavaScript."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

WEB_DIR = Path(__file__).parent / "web"
STATIC_DIR = WEB_DIR / "static"
templates = Jinja2Templates(directory=WEB_DIR / "templates")

router = APIRouter(include_in_schema=False)


@router.get("/")
async def index() -> RedirectResponse:
    return RedirectResponse("/admin")


@router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    return templates.TemplateResponse(request, "admin.html")


@router.get("/b/{slug}", response_class=HTMLResponse)
async def booking_page(request: Request, slug: str):
    return templates.TemplateResponse(request, "booking.html", {"slug": slug})


@router.get("/me", response_class=HTMLResponse)
async def my_page(request: Request):
    return templates.TemplateResponse(request, "me.html")
