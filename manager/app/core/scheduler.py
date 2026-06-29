import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler()

DEFAULT_CHECK_HOURS = 6


async def _run_update_checks() -> None:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from app.core.database import AsyncSessionLocal
    from app.core.update_checker import check_for_update, CurseForgeError
    from app.models.models import Modpack

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Modpack).options(selectinload(Modpack.instance)))
        modpacks = result.scalars().all()

    for mp in modpacks:
        try:
            available, latest = check_for_update(
                mp.cf_project_id, mp.current_file_id, mp.release_channel
            )
            async with AsyncSessionLocal() as db:
                obj = await db.get(Modpack, mp.id)
                obj.update_available = available
                obj.latest_file_id = latest.file_id if latest else None
                obj.latest_file_name = latest.display_name if latest else None
                await db.commit()
            logger.info(
                "Update check %s: available=%s latest=%s",
                mp.name, available, latest.file_id if latest else None,
            )
        except CurseForgeError as e:
            logger.warning("Update check failed for %s: %s", mp.name, e)
        except Exception as e:
            logger.exception("Unexpected error checking updates for %s: %s", mp.name, e)


def start_scheduler(check_interval_hours: int = DEFAULT_CHECK_HOURS) -> None:
    scheduler.add_job(
        _run_update_checks,
        trigger=IntervalTrigger(hours=check_interval_hours),
        id="update_check",
        replace_existing=True,
        max_instances=1,
    )
    if not scheduler.running:
        scheduler.start()
    logger.info("Scheduler started — update checks every %sh", check_interval_hours)


def reschedule(check_interval_hours: int) -> None:
    scheduler.reschedule_job(
        "update_check",
        trigger=IntervalTrigger(hours=check_interval_hours),
    )
