import json
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import SESSION_KEY, get_current_user
from app.models.models import Modpack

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


@router.get("/modpacks/{modpack_id}/excluded-mods", response_class=HTMLResponse)
async def excluded_mods_page(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)
    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)
    user = await get_current_user(request)
    try:
        excluded = json.loads(mp.excluded_mods_json or "[]")
    except ValueError:
        excluded = []
    return templates.TemplateResponse(
        request, "excluded_mods.html", {"mp": mp, "excluded": excluded, "user": user}
    )


@router.post("/modpacks/{modpack_id}/excluded-mods/add")
async def add_excluded_mod(
    request: Request,
    modpack_id: int,
    mod_id: str = Form(...),
    label: str = Form(""),
):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mod_id = mod_id.strip()
    if not mod_id:
        raise HTTPException(400, detail="Mod ID is required")

    async with AsyncSessionLocal() as db:
        mp = await db.get(Modpack, modpack_id)
        if not mp:
            raise HTTPException(404)
        try:
            excluded = json.loads(mp.excluded_mods_json or "[]")
        except ValueError:
            excluded = []

        # Avoid duplicates
        if not any(str(e["id"]) == mod_id for e in excluded):
            excluded.append({"id": mod_id, "label": label.strip() or mod_id})
            mp.excluded_mods_json = json.dumps(excluded)
            await db.commit()

    return RedirectResponse(f"/modpacks/{modpack_id}/excluded-mods", status_code=303)


@router.post("/modpacks/{modpack_id}/excluded-mods/remove")
async def remove_excluded_mod(
    request: Request,
    modpack_id: int,
    mod_id: str = Form(...),
):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    async with AsyncSessionLocal() as db:
        mp = await db.get(Modpack, modpack_id)
        if not mp:
            raise HTTPException(404)
        try:
            excluded = json.loads(mp.excluded_mods_json or "[]")
        except ValueError:
            excluded = []
        excluded = [e for e in excluded if str(e["id"]) != mod_id]
        mp.excluded_mods_json = json.dumps(excluded)
        await db.commit()

    return RedirectResponse(f"/modpacks/{modpack_id}/excluded-mods", status_code=303)
