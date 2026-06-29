"""Run once to create the admin user: python seed_admin.py [username] [password]"""
import asyncio
import sys
import bcrypt
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.models.base import Base
from app.models.models import AdminUser

DATABASE_URL = "sqlite+aiosqlite:///./manager.db"


async def main():
    username = sys.argv[1] if len(sys.argv) > 1 else "admin"
    password = sys.argv[2] if len(sys.argv) > 2 else "changeme"

    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as db:
        pw_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        db.add(AdminUser(username=username, password_hash=pw_hash))
        await db.commit()

    print(f"Admin user '{username}' created.")
    await engine.dispose()


asyncio.run(main())
