from fastapi import APIRouter, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from app.core.database import AsyncSessionLocal, get_settings
from app.core.auth import SESSION_KEY, get_current_user, hash_password, verify_password
from app.models.models import GlobalSettings, AdminUser

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def _guard(request: Request):
    if not request.session.get(SESSION_KEY):
        return RedirectResponse("/login", status_code=303)


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    if redir := _guard(request):
        return redir
    user = await get_current_user(request)
    s = await get_settings()
    return templates.TemplateResponse(
        request, "settings.html", {"user": user, "s": s, "saved": False, "error": None}
    )


@router.post("/settings", response_class=HTMLResponse)
async def settings_save(
    request: Request,
    cf_api_key: str = Form(""),
    check_interval_hours: int = Form(6),
    default_countdown_json: str = Form("[900,600,300,60,30]"),
    default_retention_count: int = Form(5),
):
    if redir := _guard(request):
        return redir

    import json
    try:
        json.loads(default_countdown_json)
    except ValueError:
        user = await get_current_user(request)
        s = await get_settings()
        return templates.TemplateResponse(
            request, "settings.html",
            {"user": user, "s": s, "saved": False,
             "error": "Countdown schedule must be valid JSON (e.g. [900,600,300,60,30])"},
        )

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(GlobalSettings).limit(1))
        s = result.scalar_one_or_none()
        if not s:
            s = GlobalSettings()
            db.add(s)
        s.cf_api_key = cf_api_key
        s.check_interval_hours = check_interval_hours
        s.default_countdown_json = default_countdown_json
        s.default_retention_count = default_retention_count
        await db.commit()

    # Update the in-memory CF API key cache
    from app.core.config import set_cf_api_key
    if cf_api_key:
        set_cf_api_key(cf_api_key)

    # Reschedule the update checker with new interval
    from app.core.scheduler import reschedule
    try:
        reschedule(check_interval_hours)
    except Exception:
        pass

    user = await get_current_user(request)
    s = await get_settings()
    return templates.TemplateResponse(
        request, "settings.html", {"user": user, "s": s, "saved": True, "error": None}
    )


@router.post("/settings/change-password", response_class=HTMLResponse)
async def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
):
    if redir := _guard(request):
        return redir

    user = await get_current_user(request)
    s = await get_settings()
    error = None

    if new_password != confirm_password:
        error = "New passwords do not match."
    elif len(new_password) < 8:
        error = "Password must be at least 8 characters."
    elif not verify_password(current_password, user.password_hash):
        error = "Current password is incorrect."
    else:
        async with AsyncSessionLocal() as db:
            u = await db.get(AdminUser, user.id)
            u.password_hash = hash_password(new_password)
            await db.commit()
        return templates.TemplateResponse(
            request, "settings.html",
            {"user": user, "s": s, "saved": False, "error": None, "pw_saved": True}
        )

    return templates.TemplateResponse(
        request, "settings.html",
        {"user": user, "s": s, "saved": False, "error": None, "pw_error": error}
    )
