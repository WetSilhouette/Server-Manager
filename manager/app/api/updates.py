import asyncio
from fastapi import APIRouter, Request, HTTPException, BackgroundTasks
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import SESSION_KEY, get_current_user
from app.core.update_checker import check_for_update, CurseForgeError
from app.models.models import Modpack, UpdateHistory

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


async def _get_modpack(modpack_id: int) -> Modpack | None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Modpack)
            .options(selectinload(Modpack.instance))
            .where(Modpack.id == modpack_id)
        )
        return result.scalar_one_or_none()


@router.post("/modpacks/{modpack_id}/check-update")
async def check_update_now(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    async with AsyncSessionLocal() as db:
        mp = await db.get(Modpack, modpack_id)
        if not mp:
            raise HTTPException(404)
        try:
            available, latest = check_for_update(
                mp.cf_project_id, mp.current_file_id, mp.release_channel
            )
            mp.update_available = available
            mp.latest_file_id = latest.file_id if latest else None
            mp.latest_file_name = latest.display_name if latest else None
            await db.commit()
        except CurseForgeError as e:
            raise HTTPException(502, detail=str(e))

    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)


@router.post("/modpacks/{modpack_id}/apply-update")
async def apply_update(
    request: Request,
    modpack_id: int,
    background_tasks: BackgroundTasks,
):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)
    if not mp.update_available or not mp.latest_file_id:
        raise HTTPException(400, detail="No update available")

    from app.core.update_workflow import run_update
    background_tasks.add_task(
        run_update,
        mp,
        mp.instance,
        mp.latest_file_id,
        mp.latest_file_name or str(mp.latest_file_id),
    )
    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)


@router.get("/modpacks/{modpack_id}/history", response_class=HTMLResponse)
async def update_history(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UpdateHistory)
            .where(UpdateHistory.modpack_id == modpack_id)
            .order_by(UpdateHistory.started_at.desc())
        )
        history = result.scalars().all()

    user = await get_current_user(request)
    return templates.TemplateResponse(
        request, "update_history.html", {"mp": mp, "history": history, "user": user}
    )
