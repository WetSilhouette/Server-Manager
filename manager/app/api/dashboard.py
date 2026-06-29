from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import get_current_user, SESSION_KEY
from app.core.docker_manager import get_status
from app.models.models import Modpack

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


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
        request, "dashboard.html", {"modpacks": modpacks, "user": user}
    )


@router.get("/api/status")
async def status_api(request: Request):
    """JSON endpoint polled by the dashboard for live container statuses."""
    if not request.session.get(SESSION_KEY):
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Modpack).options(selectinload(Modpack.instance))
        )
        modpacks = result.scalars().all()

    data = []
    for mp in modpacks:
        if mp.instance:
            live = get_status(mp.instance.container_name)
        else:
            live = "stopped"
        data.append({
            "id": mp.id,
            "name": mp.name,
            "status": live,
            "update_available": mp.update_available,
            "latest_file_name": mp.latest_file_name,
        })
    return JSONResponse(data)
