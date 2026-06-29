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
        ("modpacks", "java_version", "VARCHAR(16) NOT NULL DEFAULT 'java21'"),
        ("modpacks", "extra_env_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("modpacks", "excluded_mods_json", "TEXT NOT NULL DEFAULT '[]'"),
    ]
    for table, col, typedef in new_cols:
        try:
            await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {typedef}")
        except Exception:
            pass  # column already exists

    # Seed one global_settings row if the table is empty
    from sqlalchemy import text
    rows = (await conn.exec_driver_sql("SELECT COUNT(*) FROM global_settings")).fetchone()
    if rows and rows[0] == 0:
        await conn.exec_driver_sql(
            "INSERT INTO global_settings (cf_api_key, check_interval_hours, "
            "default_countdown_json, default_retention_count) VALUES (?, ?, ?, ?)",
            ("", 6, "[900,600,300,60,30]", 5),
        )


async def get_settings():
    from sqlalchemy import select
    from app.models.models import GlobalSettings
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(GlobalSettings).limit(1))
        return result.scalar_one_or_none()


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
