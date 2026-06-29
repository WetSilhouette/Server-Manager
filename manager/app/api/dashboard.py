from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import get_current_user, SESSION_KEY
from app.models.models import Modpack

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


async def _require_user(request: Request):
    if not request.session.get(SESSION_KEY):
        return None
    return True


@router.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return RedirectResponse("/dashboard", status_code=303)


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Modpack).options(selectinload(Modpack.instance))
        )
        modpacks = result.scalars().all()

    user = await get_current_user(request)
    return templates.TemplateResponse(
        "dashboard.html", {"request": request, "modpacks": modpacks, "user": user}
    )
