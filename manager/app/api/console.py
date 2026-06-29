import asyncio
import docker
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from app.core.database import AsyncSessionLocal
from app.core.auth import SESSION_KEY, get_current_user
from app.core.rcon_client import send_command, RconError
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


@router.get("/modpacks/{modpack_id}/console", response_class=HTMLResponse)
async def console_page(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return HTMLResponse(status_code=303, headers={"Location": "/login"})
    mp = await _get_modpack(modpack_id)
    if not mp:
        raise HTTPException(404)
    user = await get_current_user(request)
    return templates.TemplateResponse(request, "console.html", {"mp": mp, "user": user})


@router.post("/modpacks/{modpack_id}/rcon")
async def rcon_command(request: Request, modpack_id: int):
    if not request.session.get(SESSION_KEY):
        return HTMLResponse(status_code=303, headers={"Location": "/login"})
    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        raise HTTPException(404)

    form = await request.form()
    command = str(form.get("command", "")).strip()
    if not command:
        return HTMLResponse("")

    try:
        response = send_command(
            "127.0.0.1",
            mp.instance.rcon_port,
            mp.instance.rcon_password,
            command,
        )
        result = response or "(no output)"
        css_class = "rcon-ok"
    except RconError as e:
        result = f"RCON error: {e}"
        css_class = "rcon-err"

    # htmx partial — just a line to append to the log
    html = (
        f'<div class="log-line {css_class}">'
        f'<span class="log-prompt">&gt; {command}</span>'
        f'<span class="log-response">{result}</span>'
        f"</div>"
    )
    return HTMLResponse(html)


@router.websocket("/ws/modpacks/{modpack_id}/logs")
async def log_stream(websocket: WebSocket, modpack_id: int):
    await websocket.accept()

    mp = await _get_modpack(modpack_id)
    if not mp or not mp.instance:
        await websocket.send_text("[Server Manager] Modpack not found.\n")
        await websocket.close()
        return

    container_name = mp.instance.container_name
    loop = asyncio.get_event_loop()
    dc = docker.from_env()

    # Wait up to 60 s for the container to exist (e.g. just clicked Start)
    waited = 0
    while waited < 60:
        try:
            dc.containers.get(container_name)
            break
        except docker.errors.NotFound:
            if waited == 0:
                await websocket.send_text(
                    "[Server Manager] Container not started yet — waiting...\n"
                )
            await asyncio.sleep(2)
            waited += 2
    else:
        await websocket.send_text(
            "[Server Manager] Container never appeared. Start the server first.\n"
        )
        await websocket.close()
        return

    def _iter_logs():
        container = dc.containers.get(container_name)
        for chunk in container.logs(stream=True, follow=True, tail=200):
            yield chunk.decode("utf-8", errors="replace")

    try:
        gen = _iter_logs()
        while True:
            line = await loop.run_in_executor(None, next, gen, None)
            if line is None:
                break
            await websocket.send_text(line)
    except WebSocketDisconnect:
        pass
    except docker.errors.NotFound:
        await websocket.send_text("[Server Manager] Container stopped.\n")
    except Exception as e:
        await websocket.send_text(f"[Server Manager] Log stream error: {e}\n")
