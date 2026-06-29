"""
Persistent config that survives restarts.
SECRET_KEY is written to .secret_key on first run and reused thereafter.
CF_API_KEY is loaded from GlobalSettings at startup and cached in memory.
"""
import secrets
from pathlib import Path

_KEY_FILE = Path(__file__).resolve().parents[2] / ".secret_key"
_cf_api_key_cache: str = "$2a$10$l4Tm72qDj/gIODEiLrmjy.D.RgKu4HD7.tJv9ENoQdEjC4GMj2xpG"


def get_secret_key() -> str:
    if _KEY_FILE.exists():
        key = _KEY_FILE.read_text().strip()
        if len(key) >= 32:
            return key
    key = secrets.token_hex(32)
    _KEY_FILE.write_text(key)
    _KEY_FILE.chmod(0o600)
    return key


def get_cf_api_key() -> str:
    return _cf_api_key_cache


def set_cf_api_key(key: str) -> None:
    global _cf_api_key_cache
    _cf_api_key_cache = key


async def load_cf_api_key_from_db() -> None:
    """Called at startup to populate the cache from GlobalSettings."""
    from app.core.database import get_settings
    s = await get_settings()
    if s and s.cf_api_key:
        set_cf_api_key(s.cf_api_key)
