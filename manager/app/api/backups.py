import datetime
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import SESSION_KEY, get_current_user
from app.core.backup_manager import create_backup, restore_backup, prune_backups, list_backups
from app.core.docker_manager import stop_container, start_container, get_status
from app.models.models import Modpack, Backup, ServerInstance

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


async def _get_modpack(modpack_id: int) -> Modpack | None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Modpack)
            .options(selectinload(Modpack.instance), selectinload(Modpack.backups))
            .where(Modpack.id == modpack_id)
        )
        return result.scalar_one_or_none()


@router.post("/modpacks/{modpack_id}/backup")
async def backup_now(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)

    try:
        archive_path, size = create_backup(mp.name, mp.current_file_id)
        async with AsyncSessionLocal() as db:
            db.add(Backup(
                modpack_id=mp.id,
                filepath=str(archive_path),
                file_id_snapshot=mp.current_file_id,
                size_bytes=size,
            ))
            await db.commit()
        prune_backups(mp.name, mp.retention_count)
        # Sync pruning with DB
        await _sync_backup_records(mp.id, mp.name)
    except Exception as e:
        raise HTTPException(500, detail=str(e))

    return RedirectResponse(f"/modpacks/{modpack_id}/backups", status_code=303)


@router.get("/modpacks/{modpack_id}/backups", response_class=HTMLResponse)
async def backup_list(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)

    user = await get_current_user(request)
    backups = list_backups(mp.name)
    return templates.TemplateResponse(
        request, "backups.html", {"mp": mp, "backups": backups, "user": user}
    )


@router.post("/modpacks/{modpack_id}/backups/restore")
async def restore_backup_action(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)

    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)

    form = await request.form()
    filepath = str(form.get("filepath", "")).strip()
    if not filepath:
        raise HTTPException(400, detail="No backup file specified")

    try:
        # Stop the server before restoring
        was_running = get_status(mp.instance.container_name) == "running"
        if was_running:
            stop_container(mp.instance.container_name)

        restore_backup(mp.name, filepath)

        # Update DB status
        async with AsyncSessionLocal() as db:
            inst = await db.get(ServerInstance, mp.instance.id)
            inst.status = "stopped"
            await db.commit()

        # Restart if it was running before
        if was_running:
            start_container(mp.instance.container_name)
            async with AsyncSessionLocal() as db:
                inst = await db.get(ServerInstance, mp.instance.id)
                inst.status = "starting"
                await db.commit()

    except Exception as e:
        raise HTTPException(500, detail=str(e))

    return RedirectResponse(f"/modpacks/{modpack_id}/backups", status_code=303)


async def _sync_backup_records(modpack_id: int, modpack_name: str) -> None:
    """Remove DB backup rows whose files no longer exist on disk."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Backup).where(Backup.modpack_id == modpack_id)
        )
        rows = result.scalars().all()
        for row in rows:
            import os
            if not os.path.exists(row.filepath):
                await db.delete(row)
        await db.commit()
