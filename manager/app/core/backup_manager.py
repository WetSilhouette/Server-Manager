import re
import shutil
import tarfile
import datetime
from pathlib import Path
from app.core.docker_manager import SERVERS_ROOT

BACKUPS_ROOT = SERVERS_ROOT.parent / "backups"

# Only allow names that can't escape the directory structure
_SAFE_NAME_RE = re.compile(r'^[\w][\w\s\-\.]{0,126}$')


def _safe_name(modpack_name: str) -> str:
    if not _SAFE_NAME_RE.match(modpack_name):
        raise ValueError(f"Unsafe modpack name: {modpack_name!r}")
    return modpack_name


def _backup_dir(modpack_name: str) -> Path:
    d = BACKUPS_ROOT / _safe_name(modpack_name)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _data_dir(modpack_name: str) -> Path:
    return SERVERS_ROOT / _safe_name(modpack_name) / "data"


def _safe_restore_path(filepath: str | Path) -> Path:
    """Ensure the archive path is inside BACKUPS_ROOT."""
    resolved = Path(filepath).resolve()
    if not str(resolved).startswith(str(BACKUPS_ROOT.resolve())):
        raise ValueError(f"Backup path is outside backups directory: {filepath}")
    if not resolved.exists():
        raise FileNotFoundError(f"Backup archive not found: {resolved}")
    return resolved


def create_backup(modpack_name: str, file_id_snapshot: int | None = None) -> tuple[Path, int]:
    """Tar.gz the data volume. Returns (archive_path, size_bytes)."""
    data_dir = _data_dir(modpack_name)
    if not data_dir.exists():
        raise FileNotFoundError(f"Data directory not found: {data_dir}")

    timestamp = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    archive_path = _backup_dir(modpack_name) / f"{timestamp}.tar.gz"

    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(data_dir, arcname="data")

    return archive_path, archive_path.stat().st_size


def restore_backup(modpack_name: str, archive_path: str | Path) -> None:
    """
    Extract a backup archive over the data directory.
    The container must be stopped before calling this.
    """
    archive_path = _safe_restore_path(archive_path)
    data_dir = _data_dir(modpack_name)

    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive_path, "r:gz") as tar:
        safe_members = []
        for m in tar.getmembers():
            # Strip the leading "data/" prefix that was added during create_backup
            if m.name == "data" or m.name.startswith("data/"):
                m.name = m.name[len("data/"):] or "."
            # Reject any member with absolute path or directory traversal
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                continue
            if m.name == ".":
                continue
            safe_members.append(m)
        tar.extractall(data_dir, members=safe_members)


def prune_backups(modpack_name: str, retention_count: int) -> list[Path]:
    """Delete oldest archives beyond retention_count."""
    backup_dir = _backup_dir(modpack_name)
    archives = sorted(backup_dir.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime)
    to_delete = archives[: max(0, len(archives) - retention_count)]
    for p in to_delete:
        p.unlink(missing_ok=True)
    return to_delete


def list_backups(modpack_name: str) -> list[dict]:
    """Return backup metadata sorted newest-first."""
    backup_dir = _backup_dir(modpack_name)
    if not backup_dir.exists():
        return []
    archives = sorted(backup_dir.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [
        {
            "filename": p.name,
            "filepath": str(p),
            "size_bytes": p.stat().st_size,
            "created_at": datetime.datetime.utcfromtimestamp(p.stat().st_mtime),
        }
        for p in archives
    ]
