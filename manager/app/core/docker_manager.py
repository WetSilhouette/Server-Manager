import secrets
from pathlib import Path
import docker
from docker.errors import NotFound, APIError
from app.models.models import Modpack, ServerInstance

_client: docker.DockerClient | None = None

from app.core.config import get_cf_api_key
# Absolute path: manager/app/core/ -> manager/app/ -> manager/ -> project root -> servers/
SERVERS_ROOT = Path(__file__).resolve().parents[3] / "servers"
IMAGE_BASE = "itzg/minecraft-server"
IMAGE = f"{IMAGE_BASE}:java21"  # fallback used by recreate_container directly


def client() -> docker.DockerClient:
    global _client
    if _client is None:
        _client = docker.from_env()
    return _client


def _container_name(modpack_name: str) -> str:
    safe = modpack_name.lower().replace(" ", "_")
    return f"mc_{safe}"


def _parse_extra_env(modpack: Modpack) -> dict:
    import json
    try:
        extra = json.loads(modpack.extra_env_json or "{}")
        env = {str(k): str(v) for k, v in extra.items() if k}
    except (ValueError, TypeError):
        env = {}

    # Build CF_EXCLUDE_MODS from the excluded_mods list, merged with any
    # CF_EXCLUDE_MODS already in extra_env_json
    try:
        excluded = json.loads(modpack.excluded_mods_json or "[]")
        ids = [str(e["id"]) for e in excluded if e.get("id")]
    except (ValueError, TypeError, KeyError):
        ids = []

    if ids:
        existing = env.get("CF_EXCLUDE_MODS", "")
        combined = ",".join(filter(None, [existing] + ids))
        env["CF_EXCLUDE_MODS"] = combined

    return env


def _env_vars(modpack: Modpack, instance: ServerInstance) -> dict:
    env = {
        "EULA": "TRUE",
        "TYPE": "AUTO_CURSEFORGE",
        "CF_API_KEY": get_cf_api_key(),
        "CF_SLUG": modpack.cf_slug,
        "MEMORY": modpack.memory_limit,
        "ENABLE_RCON": "true",
        "RCON_PASSWORD": instance.rcon_password,
        "RCON_PORT": str(instance.rcon_port),
    }
    # Only set CF_FILE_ID when we have one; omitting it lets the image pick the latest file
    if modpack.current_file_id:
        env["CF_FILE_ID"] = str(modpack.current_file_id)
    # Extra env vars override built-in ones last so the user has full control
    env.update(_parse_extra_env(modpack))
    return env


def _port_bindings(instance: ServerInstance) -> dict:
    return {
        f"25565/tcp": instance.game_port,
        f"{instance.rcon_port}/tcp": ("127.0.0.1", instance.rcon_port),
    }


def container_name_for(modpack_name: str) -> str:
    return _container_name(modpack_name)


def generate_rcon_password() -> str:
    return secrets.token_hex(16)


def create_container(modpack: Modpack, instance: ServerInstance) -> None:
    c = client()
    try:
        old = c.containers.get(instance.container_name)
        old.remove(force=True)
    except NotFound:
        pass

    from app.core.backup_manager import _safe_name
    volume_path = str(SERVERS_ROOT / _safe_name(modpack.name) / "data")
    image = f"{IMAGE_BASE}:{modpack.java_version}"
    c.containers.run(
        image,
        name=instance.container_name,
        detach=True,
        environment=_env_vars(modpack, instance),
        ports=_port_bindings(instance),
        volumes={volume_path: {"bind": "/data", "mode": "rw"}},
        restart_policy={"Name": "no"},
    )


def start_container(container_name: str) -> None:
    c = client()
    c.containers.get(container_name).start()


def stop_container(container_name: str, timeout: int = 30) -> None:
    c = client()
    try:
        c.containers.get(container_name).stop(timeout=timeout)
    except NotFound:
        pass


def remove_container(container_name: str) -> None:
    c = client()
    try:
        c.containers.get(container_name).remove(force=True)
    except NotFound:
        pass


def restart_container(container_name: str, timeout: int = 30) -> None:
    c = client()
    c.containers.get(container_name).restart(timeout=timeout)


def get_status(container_name: str) -> str:
    """Returns: running | stopped | starting | exited | unknown"""
    try:
        ct = client().containers.get(container_name)
        state = ct.status  # created / running / paused / restarting / exited / dead
        if state == "running":
            return "running"
        if state in ("created", "restarting"):
            return "starting"
        return "stopped"
    except NotFound:
        return "stopped"


def recreate_container(modpack: Modpack, instance: ServerInstance) -> None:
    """Stop, remove, and re-create the container (used during updates)."""
    stop_container(instance.container_name)
    remove_container(instance.container_name)
    create_container(modpack, instance)
