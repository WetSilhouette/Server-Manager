import os
from fastapi import APIRouter, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import get_current_user, SESSION_KEY
from app.core.docker_manager import (
    container_name_for, generate_rcon_password,
    create_container, start_container, stop_container,
    restart_container, remove_container, get_status,
)
from app.models.models import Modpack, ServerInstance

router = APIRouter(prefix="/modpacks")
templates = Jinja2Templates(directory="app/templates")

SERVERS_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../..", "servers"))


def _guard(request: Request):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)
    return None


# ── helpers ────────────────────────────────────────────────────────────────

async def _get_modpack(modpack_id: int) -> Modpack | None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Modpack)
            .options(selectinload(Modpack.instance))
            .where(Modpack.id == modpack_id)
        )
        return result.scalar_one_or_none()


# ── list / new ──────────────────────────────────────────────────────────────

@router.get("/new", response_class=HTMLResponse)
async def new_modpack_form(request: Request):
    if redir := _guard(request):
        return redir
    user = await get_current_user(request)
    return templates.TemplateResponse(request, "modpack_form.html", {"user": user, "mp": None, "error": None})


@router.post("/new", response_class=HTMLResponse)
async def new_modpack_submit(
    request: Request,
    name: str = Form(...),
    cf_project_id: int = Form(...),
    cf_slug: str = Form(...),
    current_file_id: str = Form(""),
    release_channel: str = Form("release"),
    memory_limit: str = Form("4G"),
    auto_apply: bool = Form(False),
    retention_count: int = Form(5),
    java_version: str = Form("java21"),
    extra_env_json: str = Form("{}"),
    game_port: int = Form(25565),
    rcon_port: int = Form(25575),
):
    if redir := _guard(request):
        return redir

    file_id = int(current_file_id) if current_file_id.strip() else None
    container_name = container_name_for(name)
    rcon_password = generate_rcon_password()

    async with AsyncSessionLocal() as db:
        mp = Modpack(
            name=name,
            cf_project_id=cf_project_id,
            cf_slug=cf_slug,
            current_file_id=file_id,
            release_channel=release_channel,
            memory_limit=memory_limit,
            auto_apply=auto_apply,
            retention_count=retention_count,
            java_version=java_version,
            extra_env_json=extra_env_json,
        )
        db.add(mp)
        await db.flush()

        instance = ServerInstance(
            modpack_id=mp.id,
            container_name=container_name,
            game_port=game_port,
            rcon_port=rcon_port,
            rcon_password=rcon_password,
            status="stopped",
        )
        db.add(instance)
        await db.commit()
        mp_id = mp.id

    # Ensure data volume directory exists
    os.makedirs(os.path.join(SERVERS_ROOT, name, "data"), exist_ok=True)

    return RedirectResponse(f"/modpacks/{mp_id}", status_code=303)


# ── detail ──────────────────────────────────────────────────────────────────

@router.get("/{modpack_id}", response_class=HTMLResponse)
async def modpack_detail(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)
    user = await get_current_user(request)
    # Sync live Docker status into DB
    if mp.instance:
        live = get_status(mp.instance.container_name)
        if live != mp.instance.status:
            async with AsyncSessionLocal() as db:
                inst = await db.get(ServerInstance, mp.instance.id)
                inst.status = live
                await db.commit()
            mp.instance.status = live
    return templates.TemplateResponse(request, "modpack_detail.html", {"mp": mp, "user": user})


# ── edit ────────────────────────────────────────────────────────────────────

@router.get("/{modpack_id}/edit", response_class=HTMLResponse)
async def edit_modpack_form(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)
    user = await get_current_user(request)
    return templates.TemplateResponse(request, "modpack_form.html", {"mp": mp, "user": user, "error": None})


@router.post("/{modpack_id}/edit", response_class=HTMLResponse)
async def edit_modpack_submit(
    request: Request,
    modpack_id: int,
    name: str = Form(...),
    cf_project_id: int = Form(...),
    cf_slug: str = Form(...),
    current_file_id: str = Form(""),
    release_channel: str = Form("release"),
    memory_limit: str = Form("4G"),
    auto_apply: bool = Form(False),
    retention_count: int = Form(5),
    java_version: str = Form("java21"),
    extra_env_json: str = Form("{}"),
):
    if redir := _guard(request):
        return redir
    file_id = int(current_file_id) if current_file_id.strip() else None
    async with AsyncSessionLocal() as db:
        mp = await db.get(Modpack, modpack_id)
        if not mp:
            raise HTTPException(404)
        mp.name = name
        mp.cf_project_id = cf_project_id
        mp.cf_slug = cf_slug
        mp.current_file_id = file_id
        mp.release_channel = release_channel
        mp.memory_limit = memory_limit
        mp.auto_apply = auto_apply
        mp.retention_count = retention_count
        mp.java_version = java_version
        mp.extra_env_json = extra_env_json
        await db.commit()
    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)


# ── delete ──────────────────────────────────────────────────────────────────

@router.post("/{modpack_id}/delete")
async def delete_modpack(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)
    if mp.instance:
        remove_container(mp.instance.container_name)
    async with AsyncSessionLocal() as db:
        obj = await db.get(Modpack, modpack_id)
        await db.delete(obj)
        await db.commit()
    return RedirectResponse("/dashboard", status_code=303)


# ── control actions ─────────────────────────────────────────────────────────

@router.post("/{modpack_id}/start")
async def action_start(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)

    from docker.errors import NotFound as DockerNotFound
    from app.core.docker_manager import client as docker_client

    error_msg: str | None = None
    try:
        # Always recreate so env vars (CF_EXCLUDE_MODS, memory, etc.) are current.
        # itzg skips re-downloading mods that are already on disk so this is fast.
        try:
            ct = docker_client().containers.get(mp.instance.container_name)
            if ct.status == "running":
                status = "running"  # already up, nothing to do
            else:
                ct.remove(force=True)
                create_container(mp, mp.instance)
                status = "starting"
        except DockerNotFound:
            create_container(mp, mp.instance)
            status = "starting"
    except Exception as e:
        status = "stopped"
        error_msg = str(e)

    async with AsyncSessionLocal() as db:
        inst = await db.get(ServerInstance, mp.instance.id)
        inst.status = status
        await db.commit()

    if error_msg:
        # Re-render detail page with the error visible
        mp.instance.status = status
        user = await get_current_user(request)
        return templates.TemplateResponse(
            request, "modpack_detail.html",
            {"mp": mp, "user": user, "error": f"Failed to start: {error_msg}"},
            status_code=500,
        )
    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)


@router.post("/{modpack_id}/stop")
async def action_stop(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)
    stop_container(mp.instance.container_name)
    async with AsyncSessionLocal() as db:
        inst = await db.get(ServerInstance, mp.instance.id)
        inst.status = "stopped"
        await db.commit()
    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)


@router.post("/{modpack_id}/restart")
async def action_restart(request: Request, modpack_id: int):
    if redir := _guard(request):
        return redir
    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)
    restart_container(mp.instance.container_name)
    async with AsyncSessionLocal() as db:
        inst = await db.get(ServerInstance, mp.instance.id)
        inst.status = "starting"
        await db.commit()
    return RedirectResponse(f"/modpacks/{modpack_id}", status_code=303)
