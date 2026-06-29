"""
Update & rollback state machine.

States: idle → checking → notifying → backing_up → updating → starting → healthy
                                                                        ↘ rolling_back → healthy
"""
import asyncio
import datetime
import logging
from typing import Callable

import docker

from app.core.backup_manager import create_backup, restore_backup, prune_backups
from app.core.config import get_cf_api_key
from app.core.docker_manager import (
    IMAGE_BASE, SERVERS_ROOT,
    client as docker_client,
    stop_container, remove_container, get_status,
)
from app.core.rcon_client import broadcast_say, RconError
from app.models.models import Modpack, ServerInstance, Backup, UpdateHistory

logger = logging.getLogger(__name__)

# Per-modpack lock so we never run two workflows simultaneously
_locks: dict[int, asyncio.Lock] = {}

HEALTH_WINDOW_SECONDS = 300   # 5 minutes
MAX_CRASH_COUNT = 2
READINESS_TIMEOUT = 600       # 10 minutes to see "Done" in logs


def _lock_for(modpack_id: int) -> asyncio.Lock:
    if modpack_id not in _locks:
        _locks[modpack_id] = asyncio.Lock()
    return _locks[modpack_id]


# ── helpers ──────────────────────────────────────────────────────────────────

async def _set_status(modpack_id: int, status: str, db_factory: Callable) -> None:
    from sqlalchemy import select
    from app.models.models import ServerInstance
    async with db_factory() as db:
        result = await db.execute(
            select(ServerInstance).where(ServerInstance.modpack_id == modpack_id)
        )
        inst = result.scalar_one_or_none()
        if inst:
            inst.status = status
            await db.commit()


async def _log_update(
    modpack_id: int,
    old_file_id: int | None,
    new_file_id: int | None,
    status: str,
    started_at: datetime.datetime,
    log_text: str,
    db_factory: Callable,
) -> None:
    async with db_factory() as db:
        db.add(UpdateHistory(
            modpack_id=modpack_id,
            old_file_id=old_file_id,
            new_file_id=new_file_id,
            status=status,
            started_at=started_at,
            finished_at=datetime.datetime.utcnow(),
            log_text=log_text,
        ))
        await db.commit()


def _recreate_container(mp: Modpack, inst: ServerInstance, new_file_id: int | None) -> None:
    """Stop, remove, rebuild container env with new file ID, and start."""
    stop_container(inst.container_name, timeout=60)
    remove_container(inst.container_name)

    dc = docker_client()
    env = {
        "EULA": "TRUE",
        "TYPE": "AUTO_CURSEFORGE",
        "CF_API_KEY": get_cf_api_key(),
        "CF_SLUG": mp.cf_slug,
        "MEMORY": mp.memory_limit,
        "ENABLE_RCON": "true",
        "RCON_PASSWORD": inst.rcon_password,
        "RCON_PORT": str(inst.rcon_port),
        "FORCE_REDOWNLOAD": "true",
    }
    if new_file_id:
        env["CF_FILE_ID"] = str(new_file_id)

    from app.core.docker_manager import _parse_extra_env
    env.update(_parse_extra_env(mp))

    volume_path = str(SERVERS_ROOT / mp.name / "data")
    port_bindings = {
        "25565/tcp": inst.game_port,
        f"{inst.rcon_port}/tcp": ("127.0.0.1", inst.rcon_port),
    }
    image = f"{IMAGE_BASE}:{mp.java_version}"
    dc.containers.run(
        image,
        name=inst.container_name,
        detach=True,
        environment=env,
        ports=port_bindings,
        volumes={volume_path: {"bind": "/data", "mode": "rw"}},
        restart_policy={"Name": "no"},
    )


async def _wait_for_ready(container_name: str, timeout: int = READINESS_TIMEOUT) -> bool:
    """
    Tail container logs until we see the 'Done' readiness string or timeout.
    Returns True on success, False on timeout or container exit.
    """
    loop = asyncio.get_event_loop()
    deadline = asyncio.get_event_loop().time() + timeout

    def _iter():
        dc = docker_client()
        try:
            ct = dc.containers.get(container_name)
            for chunk in ct.logs(stream=True, follow=True, tail=0):
                line = chunk.decode("utf-8", errors="replace")
                yield line
                ct.reload()
                if ct.status not in ("running", "restarting", "created"):
                    return
        except docker.errors.NotFound:
            return

    gen = _iter()
    while True:
        if asyncio.get_event_loop().time() > deadline:
            return False
        try:
            line = await loop.run_in_executor(None, next, gen, None)
        except StopIteration:
            return False
        if line is None:
            return False
        if "Done (" in line and "For help, type" in line:
            return True
        # Check if container died
        try:
            ct = docker_client().containers.get(container_name)
            if ct.status in ("exited", "dead"):
                return False
        except docker.errors.NotFound:
            return False


async def _detect_crash_loop(container_name: str, window: int = HEALTH_WINDOW_SECONDS) -> bool:
    """
    Monitor for MAX_CRASH_COUNT restarts within `window` seconds after startup.
    Returns True if crash-loop detected.
    """
    dc = docker_client()
    crashes = 0
    deadline = asyncio.get_event_loop().time() + window

    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(10)
        try:
            ct = dc.containers.get(container_name)
            if ct.status in ("exited", "dead"):
                crashes += 1
                logger.warning("Container %s exited (crash %d)", container_name, crashes)
                if crashes >= MAX_CRASH_COUNT:
                    return True
                # Give it a moment before checking again
                await asyncio.sleep(5)
        except docker.errors.NotFound:
            return True

    return False


def _broadcast(inst: ServerInstance, message: str) -> None:
    try:
        broadcast_say("127.0.0.1", inst.rcon_port, inst.rcon_password, message)
    except RconError:
        pass  # server may not be running; best-effort


# ── main workflow ─────────────────────────────────────────────────────────────

async def run_update(
    mp: Modpack,
    inst: ServerInstance,
    new_file_id: int,
    new_file_name: str,
    countdown_seconds: list[int] | None = None,
) -> None:
    """
    Full update workflow. Runs in a background task.
    All DB writes use a fresh session per operation to avoid cross-task conflicts.
    """
    from app.core.database import AsyncSessionLocal

    lock = _lock_for(mp.id)
    if lock.locked():
        logger.warning("Update already running for %s — skipping", mp.name)
        return

    async with lock:
        old_file_id = mp.current_file_id
        started_at = datetime.datetime.utcnow()
        log_lines: list[str] = []

        def log(msg: str) -> None:
            logger.info("[%s] %s", mp.name, msg)
            log_lines.append(msg)

        if countdown_seconds is None:
            import json
            try:
                countdown_seconds = json.loads(mp.countdown_schedule_json)
            except Exception:
                countdown_seconds = [900, 600, 300, 60, 30]

        # ── 1. Notify ──────────────────────────────────────────────────────
        await _set_status(mp.id, "notifying", AsyncSessionLocal)
        log(f"Update available: {new_file_name} (file {new_file_id}). Notifying players.")

        sorted_times = sorted(set(countdown_seconds), reverse=True)
        prev = None
        for secs in sorted_times:
            if prev is not None:
                wait = prev - secs
                if wait > 0:
                    await asyncio.sleep(wait)
            _broadcast(inst, f"Server updating to {new_file_name} in {secs}s")
            log(f"Broadcast: {secs}s warning")
            prev = secs
        if prev:
            await asyncio.sleep(prev)

        # ── 2. Back up ────────────────────────────────────────────────────
        await _set_status(mp.id, "backing_up", AsyncSessionLocal)
        log("Stopping server for backup.")
        stop_container(inst.container_name, timeout=60)

        try:
            archive_path, size = create_backup(mp.name, old_file_id)
            async with AsyncSessionLocal() as db:
                db.add(Backup(
                    modpack_id=mp.id,
                    filepath=str(archive_path),
                    file_id_snapshot=old_file_id,
                    size_bytes=size,
                ))
                await db.commit()
            prune_backups(mp.name, mp.retention_count)
            log(f"Backup created: {archive_path.name} ({size // 1024 // 1024} MB)")
        except Exception as e:
            log(f"Backup failed: {e} — aborting update")
            await _set_status(mp.id, "stopped", AsyncSessionLocal)
            await _log_update(mp.id, old_file_id, new_file_id, "failed", started_at,
                              "\n".join(log_lines), AsyncSessionLocal)
            return

        # ── 3. Update ─────────────────────────────────────────────────────
        await _set_status(mp.id, "updating", AsyncSessionLocal)
        log(f"Recreating container with CF_FILE_ID={new_file_id}")
        try:
            _recreate_container(mp, inst, new_file_id)
        except Exception as e:
            log(f"Container recreate failed: {e}")
            await _rollback(mp, inst, old_file_id, archive_path, log, started_at,
                            new_file_id, log_lines, AsyncSessionLocal)
            return

        # ── 4. Wait for readiness ─────────────────────────────────────────
        await _set_status(mp.id, "starting", AsyncSessionLocal)
        log("Waiting for server readiness…")
        ready = await _wait_for_ready(inst.container_name, timeout=READINESS_TIMEOUT)

        if not ready:
            log("Server did not become ready in time — rolling back")
            await _rollback(mp, inst, old_file_id, archive_path, log, started_at,
                            new_file_id, log_lines, AsyncSessionLocal)
            return

        log("Server ready. Monitoring for crash-loop…")

        # ── 5. Crash-loop detection ───────────────────────────────────────
        crashed = await _detect_crash_loop(inst.container_name)
        if crashed:
            log("Crash-loop detected — rolling back")
            await _rollback(mp, inst, old_file_id, archive_path, log, started_at,
                            new_file_id, log_lines, AsyncSessionLocal)
            return

        # ── 6. Success ────────────────────────────────────────────────────
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select as sa_select
            result = await db.execute(
                sa_select(Modpack).where(Modpack.id == mp.id)
            )
            obj = result.scalar_one()
            obj.current_file_id = new_file_id
            obj.update_available = False
            obj.latest_file_id = None
            obj.latest_file_name = None
            await db.commit()

        await _set_status(mp.id, "running", AsyncSessionLocal)
        log("Update successful!")
        _broadcast(inst, f"Server updated to {new_file_name}. Enjoy!")
        await _log_update(mp.id, old_file_id, new_file_id, "success", started_at,
                          "\n".join(log_lines), AsyncSessionLocal)


async def _rollback(
    mp, inst, old_file_id, archive_path, log, started_at,
    new_file_id, log_lines, AsyncSessionLocal,
) -> None:
    await _set_status(mp.id, "rolling_back", AsyncSessionLocal)
    log("Rolling back: stopping container and restoring backup…")
    try:
        stop_container(inst.container_name, timeout=30)
        restore_backup(mp.name, archive_path)
        log("Backup restored. Restarting old version…")
        _recreate_container(mp, inst, old_file_id)
        ready = await _wait_for_ready(inst.container_name, timeout=READINESS_TIMEOUT)
        if ready:
            await _set_status(mp.id, "running", AsyncSessionLocal)
            _broadcast(inst, "Update failed — server restored to previous version.")
            log("Rollback successful.")
        else:
            await _set_status(mp.id, "stopped", AsyncSessionLocal)
            log("Rollback: server failed to start. Manual intervention required.")
    except Exception as e:
        log(f"Rollback error: {e}")
        await _set_status(mp.id, "stopped", AsyncSessionLocal)

    await _log_update(mp.id, old_file_id, new_file_id, "rolled_back", started_at,
                      "\n".join(log_lines), AsyncSessionLocal)
