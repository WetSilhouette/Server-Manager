import bcrypt
from fastapi import Request, HTTPException, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.models import AdminUser

SESSION_KEY = "admin_id"


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


async def get_current_user(request: Request) -> AdminUser | None:
    user_id = request.session.get(SESSION_KEY)
    if not user_id:
        return None
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(AdminUser).where(AdminUser.id == user_id))
        return result.scalar_one_or_none()


def require_auth(request: Request):
    if not request.session.get(SESSION_KEY):
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login"},
        )
