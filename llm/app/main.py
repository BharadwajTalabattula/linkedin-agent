from pathlib import Path
from datetime import datetime
import logging
from typing import Any, Optional
from uuid import UUID, uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.config import settings

logger = logging.getLogger(__name__)

app = FastAPI(title="LinkedIn Bot LLM")


async def _notify_controller_failure(post_id: UUID) -> None:
    """Make sure a background exception cannot leave the dashboard forever generating."""
    if not settings.controller_url:
        return
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.post(
                f"{settings.controller_url.rstrip('/')}/ready",
                json={"post_id": str(post_id), "status": "failed"},
            )
    except httpx.HTTPError:
        logger.exception(
            "controller_failure_callback_failed",
            extra={"post_id": str(post_id)},
        )

class RankRequest(BaseModel):
    items: list[dict[str, Any]] = []
    topic: Optional[str] = None

class DraftRequest(BaseModel):
    item: Optional[dict[str, Any]] = None
    topic: Optional[str] = None


class ImageGenerateRequest(BaseModel):
    description: Optional[Any] = None
    topic_id: Optional[UUID] = None
    image_status: str = "GENERATED"


class RegenerateRequest(BaseModel):
    post_id: UUID
    rating: int = Field(ge=1, le=5)
    feedback: Optional[str] = Field(default=None, max_length=4000)


class NextPostTimeRequest(BaseModel):
    post_id: UUID
    linkedin_status: str = Field(min_length=1, max_length=50)
    posted_at: datetime


async def _execute_trigger(trigger: dict[str, Any], post_id: UUID) -> None:
    """Build and execute one persisted strategy plan in the background."""
    from app.agents import orchestrator, strategy

    try:
        plan = await strategy.run({"trigger": trigger["trigger"], **trigger, "post_id": str(post_id)})
        result = await orchestrator.run(plan)
        logger.info(
            "background_plan_finished",
            extra={"post_id": str(post_id), "status": result.get("status")},
        )
    except Exception:
        logger.exception(
            "background_plan_failed",
            extra={"post_id": str(post_id), "trigger": trigger["trigger"]},
        )
        await _notify_controller_failure(post_id)


async def _schedule_with_controller(post_id: UUID, next_run_at: Optional[datetime]) -> bool:
    if not settings.controller_url:
        logger.error(
            "controller_scheduler_not_configured",
            extra={"post_id": str(post_id)},
        )
        raise HTTPException(status_code=503, detail="CONTROLLER_URL is not configured.")

    payload = {"next_run_at": next_run_at.isoformat() if next_run_at else None}
    logger.info(
        "controller_schedule_requested",
        extra={"post_id": str(post_id), "next_run_at": payload["next_run_at"]},
    )
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{settings.controller_url.rstrip('/')}/schedule",
                json=payload,
            )
    except httpx.HTTPError as exc:
        logger.error(
            "controller_scheduler_unreachable",
            extra={"post_id": str(post_id), "error": str(exc)},
        )
        raise HTTPException(status_code=502, detail="Could not reach the controller scheduler.") from exc

    if not response.is_success:
        logger.error(
            "controller_scheduler_rejected",
            extra={"post_id": str(post_id), "status_code": response.status_code},
        )
        raise HTTPException(
            status_code=502,
            detail=f"Controller scheduler returned HTTP {response.status_code}.",
        )
    return True


@app.get("/health")
def health():
    return {"service": "llm", "status": "ok"}


@app.post("/newpost", status_code=202)
async def new_post(background_tasks: BackgroundTasks):
    post_id = uuid4()
    background_tasks.add_task(
        _execute_trigger,
        {"trigger": "new"},
        post_id,
    )
    return {"status": "accepted", "post_id": str(post_id), "trigger": "new"}


@app.post("/regenerate", status_code=202)
async def regenerate(request: RegenerateRequest, background_tasks: BackgroundTasks):
    background_tasks.add_task(
        _execute_trigger,
        {
            "trigger": "regenerate",
            "rating": request.rating,
            "feedback": request.feedback,
        },
        request.post_id,
    )
    return {
        "status": "accepted",
        "post_id": str(request.post_id),
        "trigger": "regenerate",
    }


@app.post("/nextposttime")
async def next_post_time(request: NextPostTimeRequest):
    from app.agents.scheduling import get_next_post_time

    scheduled_time = await get_next_post_time(
        post_id=request.post_id,
        linkedin_status=request.linkedin_status,
        posted_at=request.posted_at,
    )
    await _schedule_with_controller(request.post_id, scheduled_time)
    return {
        "status": "scheduled",
        "post_id": str(request.post_id),
        "next_run_at": scheduled_time.isoformat() if scheduled_time else None,
    }

@app.post("/rank")
def rank(request: RankRequest):
    # TODO: rank gathered items using recency, relevance, novelty, and source quality.
    selected = request.items[0] if request.items else None
    return {"selected_item": selected, "count": len(request.items)}

@app.post("/draft")
def draft(request: DraftRequest):
    # TODO: call your configured LLM, then add research and fact-check/critic stages.
    title = (request.item or {}).get("title", request.topic or "Selected topic")
    return {"body": f"Draft about {title}. Replace this placeholder with LLM-generated content.", "source": request.item}


@app.post("/topics/generate")
async def generate_topics():
    from app.agents.topic import generate_current_topics

    try:
        generated = await generate_current_topics()
    except ValueError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return generated


@app.post("/research/run")
async def run_research():
    from app.agents.research import research_current_topics

    try:
        return await research_current_topics()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/ranking/run")
async def run_ranking():
    from app.agents.ranking import rank_current_topics

    try:
        return await rank_current_topics()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/images/generate")
async def generate_image(request: ImageGenerateRequest):
    from app.agents.image import generate_image as generate_image_asset

    try:
        return await generate_image_asset(
            description=request.description,
            topic_id=request.topic_id,
            image_status=request.image_status,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/images/{image_id}/file")
def get_image_file(image_id: UUID):
    from app.core.db import SessionLocal
    from sqlalchemy import text

    with SessionLocal() as db:
        row = db.execute(
            text("SELECT image_name, file_path FROM linkedin_images WHERE id = :id"),
            {"id": image_id},
        ).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Image was not found.")

    path = Path(row["file_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Image file is no longer available in the LLM pod.")
    media_type = "image/jpeg" if path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    return FileResponse(path, media_type=media_type, filename=row["image_name"])
