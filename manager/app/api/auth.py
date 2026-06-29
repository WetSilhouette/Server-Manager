import time
from collections import defaultdict
from fastapi import APIRouter, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from app.core.database import get_db, AsyncSessionLocal
from app.core.auth import verify_password, SESSION_KEY
from app.models.models import AdminUser
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

# Simple in-memory rate limiter: max 5 attempts per IP per 60s
_attempts: dict[str, list[float]] = defaultdict(list)
_LIMIT = 5
_WINDOW = 60


def _is_rate_limited(ip: str) -> bool:
    now = time.time()
    _attempts[ip] = [t for t in _attempts[ip] if now - t < _WINDOW]
    if len(_attempts[ip]) >= _LIMIT:
        return True
    _attempts[ip].append(now)
    return False


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if request.session.get(SESSION_KEY):
        return RedirectResponse("/dashboard", status_code=303)
    csrf = request.session.setdefault("csrf", __import__("secrets").token_hex(16))
    return templates.TemplateResponse("login.html", {"request": request, "csrf_token": csrf})


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(...),
):
    ip = request.client.host

    if csrf_token != request.session.get("csrf"):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Invalid request.", "csrf_token": csrf_token},
            status_code=400,
        )

    if _is_rate_limited(ip):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Too many attempts. Try again shortly.", "csrf_token": csrf_token},
            status_code=429,
        )

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(AdminUser).where(AdminUser.username == username))
        user = result.scalar_one_or_none()

    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Invalid credentials.", "csrf_token": csrf_token},
            status_code=401,
        )

    request.session[SESSION_KEY] = user.id
    return RedirectResponse("/dashboard", status_code=303)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)
