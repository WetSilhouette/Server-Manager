from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.core.auth import SESSION_KEY
from app.core.update_checker import check_for_update, CurseForgeError
from app.models.models import Modpack

router = APIRouter()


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
