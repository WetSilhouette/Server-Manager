import secrets
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from app.core.database import init_db
from app.api.auth import router as auth_router
from app.api.dashboard import router as dashboard_router
from app.api.modpacks import router as modpacks_router
from app.api.console import router as console_router
from app.api.updates import router as updates_router
from app.api.backups import router as backups_router
from app.api.settings import router as settings_router

SECRET_KEY = secrets.token_hex(32)  # replaced by env var in production


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    from app.core.scheduler import start_scheduler
    start_scheduler()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, session_cookie="sm_session", https_only=False)
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(modpacks_router)
app.include_router(console_router)
app.include_router(updates_router)
app.include_router(backups_router)
app.include_router(settings_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
