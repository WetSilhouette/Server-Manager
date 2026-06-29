from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.models.base import Base

DATABASE_URL = "sqlite+aiosqlite:///./manager.db"

engine = create_async_engine(DATABASE_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Add new columns to existing DB without dropping data
        await _migrate(conn)


async def _migrate(conn) -> None:
    new_cols = [
        ("modpacks", "update_available", "INTEGER NOT NULL DEFAULT 0"),
        ("modpacks", "latest_file_id", "INTEGER"),
        ("modpacks", "latest_file_name", "VARCHAR(256)"),
    ]
    for table, col, typedef in new_cols:
        try:
            await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {typedef}")
        except Exception:
            pass  # column already exists


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
