import tarfile
import datetime
import os
from pathlib import Path
from app.core.docker_manager import SERVERS_ROOT

BACKUPS_ROOT = SERVERS_ROOT.parent / "backups"


def _backup_dir(modpack_name: str) -> Path:
    d = BACKUPS_ROOT / modpack_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _data_dir(modpack_name: str) -> Path:
    return SERVERS_ROOT / modpack_name / "data"


def create_backup(modpack_name: str, file_id_snapshot: int | None = None) -> tuple[Path, int]:
    """
    Tar.gz the data volume.
    Returns (archive_path, size_bytes).
    """
    data_dir = _data_dir(modpack_name)
    if not data_dir.exists():
        raise FileNotFoundError(f"Data directory not found: {data_dir}")

    timestamp = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    archive_path = _backup_dir(modpack_name) / f"{timestamp}.tar.gz"

    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(data_dir, arcname="data")

    size = archive_path.stat().st_size
    return archive_path, size


def restore_backup(modpack_name: str, archive_path: str | Path) -> None:
    """
    Extract the backup archive over the data directory, replacing all contents.
    The container must be stopped before calling this.
    """
    archive_path = Path(archive_path)
    if not archive_path.exists():
        raise FileNotFoundError(f"Backup archive not found: {archive_path}")

    data_dir = _data_dir(modpack_name)
    # Remove existing data dir contents
    import shutil
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive_path, "r:gz") as tar:
        # Archive contains a top-level "data/" folder — strip it
        members = []
        for m in tar.getmembers():
            # Rewrite "data/..." -> "..."
            if m.name.startswith("data/") or m.name == "data":
                m.name = m.name[len("data/"):] or "."
                members.append(m)
            else:
                members.append(m)
        tar.extractall(data_dir, members=[m for m in members if m.name != "."])


def prune_backups(modpack_name: str, retention_count: int) -> list[Path]:
    """Delete oldest archives beyond retention_count. Returns list of deleted paths."""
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
    result = []
    for p in archives:
        stat = p.stat()
        result.append({
            "filename": p.name,
            "filepath": str(p),
            "size_bytes": stat.st_size,
            "created_at": datetime.datetime.utcfromtimestamp(stat.st_mtime),
        })
    return result
