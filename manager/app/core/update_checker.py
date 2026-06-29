import httpx
from dataclasses import dataclass

CF_API_KEY = "$2a$10$l4Tm72qDj/gIODEiLrmjy.D.RgKu4HD7.tJv9ENoQdEjC4GMj2xpG"
CF_BASE = "https://api.curseforge.com/v1"

RELEASE_CHANNEL = {"release": 1, "beta": 2, "alpha": 3}


@dataclass
class CurseForgeFile:
    file_id: int
    display_name: str
    game_versions: list[str]
    release_type: int  # 1=release, 2=beta, 3=alpha


class CurseForgeError(Exception):
    pass


def _headers() -> dict:
    return {"x-api-key": CF_API_KEY, "Accept": "application/json"}


def get_mod_files(project_id: int, game_version: str | None = None) -> list[CurseForgeFile]:
    params: dict = {"pageSize": 50, "sortField": 1, "sortOrder": "desc"}
    if game_version:
        params["gameVersion"] = game_version

    try:
        with httpx.Client(timeout=15) as client:
            r = client.get(
                f"{CF_BASE}/mods/{project_id}/files",
                headers=_headers(),
                params=params,
            )
            r.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise CurseForgeError(f"CurseForge API error {e.response.status_code}: {e.response.text}") from e
    except httpx.RequestError as e:
        raise CurseForgeError(f"Network error: {e}") from e

    files = []
    for f in r.json().get("data", []):
        files.append(CurseForgeFile(
            file_id=f["id"],
            display_name=f["displayName"],
            game_versions=f.get("gameVersions", []),
            release_type=f["releaseType"],
        ))
    return files


def get_latest_file(
    project_id: int,
    release_channel: str = "release",
    game_version: str | None = None,
) -> CurseForgeFile | None:
    """Return the newest file that satisfies the release channel filter."""
    channel_threshold = RELEASE_CHANNEL.get(release_channel, 1)
    files = get_mod_files(project_id, game_version)
    for f in files:
        if f.release_type <= channel_threshold:
            return f
    return None


def check_for_update(
    project_id: int,
    current_file_id: int | None,
    release_channel: str = "release",
    game_version: str | None = None,
) -> tuple[bool, CurseForgeFile | None]:
    """
    Returns (update_available, latest_file).
    update_available is True when latest file_id != current_file_id.
    """
    latest = get_latest_file(project_id, release_channel, game_version)
    if latest is None:
        return False, None
    if current_file_id is None or latest.file_id != current_file_id:
        return True, latest
    return False, latest
