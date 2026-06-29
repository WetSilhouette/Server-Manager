from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from app.core.config import get_secret_key, load_cf_api_key_from_db
from app.core.database import init_db
from app.api.auth import router as auth_router
from app.api.dashboard import router as dashboard_router
from app.api.modpacks import router as modpacks_router
from app.api.console import router as console_router
from app.api.updates import router as updates_router
from app.api.backups import router as backups_router
from app.api.settings import router as settings_router
from app.api.excluded_mods import router as excluded_mods_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await load_cf_api_key_from_db()
    from app.core.scheduler import start_scheduler
    start_scheduler()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=get_secret_key(),
    session_cookie="sm_session",
    https_only=False,    # set True if you ever put this behind TLS
    same_site="strict",  # CSRF mitigation
    max_age=43200,       # 12-hour session lifetime
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(modpacks_router)
app.include_router(console_router)
app.include_router(updates_router)
app.include_router(backups_router)
app.include_router(settings_router)
app.include_router(excluded_mods_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
