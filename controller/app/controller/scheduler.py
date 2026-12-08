"""Durable controller scheduler for the next LinkedIn post run."""

import logging
from datetime import datetime, time, timedelta
from typing import Any, Dict, Optional
from uuid import uuid4
from zoneinfo import ZoneInfo

from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.controller import pipeline
from app.core.db import engine, SessionLocal


logger = logging.getLogger(__name__)
router = APIRouter(tags=["scheduler"])
IST = ZoneInfo("Asia/Kolkata")
JOB_ID = "linkedin-post-generation"


class ScheduleRequest(BaseModel):
    next_run_at: Optional[datetime] = None


_scheduler: Optional[AsyncIOScheduler] = None


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(
            timezone=IST,
            jobstores={
                "default": SQLAlchemyJobStore(
                    engine=engine,
                    tablename="apscheduler_jobs",
                )
            },
        )
    return _scheduler


def _default_next_run_at(now: Optional[datetime] = None) -> datetime:
    current = (now or datetime.now(IST)).astimezone(IST)
    candidate = datetime.combine(current.date(), time(9, 0), tzinfo=IST)
    if candidate <= current:
        candidate += timedelta(days=1)
    return candidate


def _normalize_run_at(value: Optional[datetime]) -> datetime:
    if value is None:
        return _default_next_run_at()
    if value.tzinfo is None:
        return value.replace(tzinfo=IST)
    return value.astimezone(IST)


async def _run_pipeline_job() -> Dict[str, Any]:
    try:
        result = await pipeline.start()
        logger.info(
            "scheduled_pipeline_started",
            extra={"post_id": result.get("post_id")},
        )
        return result
    except Exception:
        logger.exception("scheduled_pipeline_failed", extra={"post_id": None})
        raise


def _log_schedule(next_run_at: datetime, reason: str) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO schedule_log (id, next_run_at, reason)
                VALUES (:id, :next_run_at, :reason)
            """),
            {
                "id": uuid4(),
                "next_run_at": next_run_at,
                "reason": reason,
            },
        )


def schedule_next_run(
    next_run_at: Optional[datetime],
    *,
    reason: str = "LLM next-post schedule",
) -> datetime:
    """Replace the pending job and persist the selected run time."""
    scheduler = get_scheduler()
    if not scheduler.running:
        scheduler.start()

    run_at = _normalize_run_at(next_run_at)
    scheduler.add_job(
        _run_pipeline_job,
        trigger=DateTrigger(run_date=run_at, timezone=IST),
        id=JOB_ID,
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
    )
    _log_schedule(run_at, reason)
    logger.info(
        "pipeline_job_scheduled",
        extra={"post_id": None, "next_run_at": run_at.isoformat(), "reason": reason},
    )
    return run_at


def start_scheduler() -> None:
    scheduler = get_scheduler()
    if not scheduler.running:
        scheduler.start()
    if scheduler.get_job(JOB_ID) is None:
        schedule_next_run(None, reason="Default 9:00 AM IST schedule")


def stop_scheduler() -> None:
    scheduler = get_scheduler()
    if scheduler.running:
        scheduler.shutdown(wait=False)


@router.post("/schedule")
async def schedule(request: ScheduleRequest) -> Dict[str, Any]:
    try:
        run_at = schedule_next_run(request.next_run_at)
    except Exception as exc:
        logger.exception("schedule_request_failed", extra={"post_id": None})
        raise HTTPException(status_code=502, detail=f"Could not schedule the next post: {exc}") from exc
    return {
        "status": "scheduled",
        "job_id": JOB_ID,
        "next_run_at": run_at.isoformat(),
        "timezone": "Asia/Kolkata",
    }
