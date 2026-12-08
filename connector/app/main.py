from pathlib import Path
from datetime import datetime, timezone
import logging
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text

from app.connector.linkedin.authorization import router as linkedin_auth_router
from app.connector.linkedin.authentication import router as linkedin_callback_router
from app.connector.linkedin.publish import PublishError, publish_linkedin_post, router as linkedin_publish_router
from app.connector.telegram.authentication import router as telegram_router
from app.core.config import settings
from app.core.db import SessionLocal

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
FEEDBACK_DIR = BASE_DIR / "connector" / "telegram" / "user_feedback"
# Image generation currently writes to the shared repository-level directory.
# Keep the public route read-only and expose only a basename so a feedback URL
# cannot be used for path traversal.
GENERATED_IMAGES_DIR = BASE_DIR.parent.parent / "generated_images"

app = FastAPI(
    title="LinkedIn Bot Connector API",
    version="1.0.0",
)

# LinkedIn OAuth routes
app.include_router(linkedin_auth_router)
app.include_router(linkedin_callback_router)
app.include_router(linkedin_publish_router)

# Telegram configuration & bot verification routes
app.include_router(telegram_router)

# Mount user feedback static files (CSS & JS)
if FEEDBACK_DIR.exists():
    app.mount(
        "/telegram/feedback/static",
        StaticFiles(directory=str(FEEDBACK_DIR)),
        name="feedback_static",
    )


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/telegram/feedback")
def get_feedback_page(
    id: Optional[int] = Query(default=None),
    run_id: Optional[int] = Query(default=None),
):
    html_file = FEEDBACK_DIR / "feedback.html"
    if not html_file.exists():
        raise HTTPException(status_code=404, detail="Feedback page not found.")
    return FileResponse(str(html_file))


@app.get("/telegram/feedback/image/{filename}")
def get_feedback_image(filename: str):
    """Serve a generated image to the public Telegram review page."""
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name:
        raise HTTPException(status_code=400, detail="Invalid image filename.")

    image_file = GENERATED_IMAGES_DIR / safe_name
    if not image_file.is_file():
        raise HTTPException(status_code=404, detail="Feedback image not found.")

    media_type = "image/jpeg" if image_file.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    return FileResponse(str(image_file), media_type=media_type, filename=safe_name)


@app.get("/telegram/feedback/data")
def get_feedback_data(
    id: Optional[int] = Query(default=None),
    run_id: Optional[int] = Query(default=None),
):
    target_id = id or run_id
    if not target_id:
        raise HTTPException(status_code=400, detail="Missing run ID parameter.")

    with SessionLocal() as db:
        run = db.execute(
            text("""
                SELECT
                    pm.id,
                    pm.topic,
                    pm.status,
                    pm.current_stage,
                    pm.draft_post,
                    pm.created_on,
                    image.image_name
                FROM pipeline_monitor
                AS pm
                LEFT JOIN LATERAL (
                    SELECT li.image_name
                    FROM linkedin_images AS li
                    LEFT JOIN current_topics AS ct ON ct.topic_id = li.topic_id
                    WHERE (
                        pm.topic IS NOT NULL
                        AND pm.topic <> ''
                        AND ct.topic = pm.topic
                    )
                    OR li.created_at >= pm.created_on
                    ORDER BY
                        CASE WHEN ct.topic = pm.topic THEN 0 ELSE 1 END,
                        li.created_at DESC
                    LIMIT 1
                ) AS image ON TRUE
                WHERE pm.id = :id
            """),
            {"id": target_id},
        ).mappings().first()

        author = db.execute(
            text("""
                SELECT member_name
                FROM linkedin_tokens
                ORDER BY updated_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    if not run:
        raise HTTPException(
            status_code=404,
            detail=f"Draft run #{target_id} not found.",
        )

    return {
        "run_id": run["id"],
        "topic": run["topic"],
        "status": run["status"],
        "current_stage": run["current_stage"],
        "draft_post": run["draft_post"],
        "author_name": author["member_name"] if author else "Bharadwaj Talabattula",
        "created_on": run["created_on"].isoformat() if run["created_on"] else None,
        "image_url": (
            f"/telegram/feedback/image/{run['image_name']}"
            if run.get("image_name") else None
        ),
    }


class FeedbackActionRequest(BaseModel):
    run_id: int
    action: str  # post, regenerate, reject
    rating: Optional[int] = None
    notes: Optional[str] = None
    token: Optional[str] = None


async def _controller_request(path: str, payload: dict) -> dict:
    """Forward review decisions to the controller state machine."""
    base_url = (settings.controller_url or "").rstrip("/")
    if not base_url:
        raise RuntimeError("CONTROLLER_URL is not configured in connector/.env.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(f"{base_url}{path}", json=payload)
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the controller service.") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("Controller returned invalid JSON.") from exc
    if not response.is_success:
        raise RuntimeError(str(data.get("detail") or "Controller rejected the request."))
    return data


def _post_id_for_run(run_id: int) -> Optional[str]:
    with SessionLocal() as db:
        row = db.execute(
            text("SELECT post_id FROM post_pipeline_state WHERE monitor_id = :run_id"),
            {"run_id": run_id},
        ).mappings().first()
    return str(row["post_id"]) if row and row.get("post_id") else None


def _update_legacy_monitor(run_id: int, *, status: str, stage: str, action: str, error: Optional[str] = None) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE pipeline_monitor
                SET status = :status,
                    current_stage = :stage,
                    telegram_status = :action,
                    error_message = :error,
                    updated_on = NOW()
                WHERE id = :id
            """),
            {
                "id": run_id,
                "status": status,
                "stage": stage,
                "action": action,
                "error": error,
            },
        )


@app.post("/telegram/feedback/action")
async def process_feedback_action(payload: FeedbackActionRequest):
    valid_actions = ["post", "regenerate", "reject"]
    if payload.action not in valid_actions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid action. Must be one of {valid_actions}",
        )

    with SessionLocal() as db:
        run = db.execute(
            text("SELECT id, status FROM pipeline_monitor WHERE id = :id"),
            {"id": payload.run_id},
        ).mappings().first()

        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")

        if payload.action == "post" and run["status"] == "PUBLISHED":
            return {
                "success": True,
                "action": payload.action,
                "message": "This draft was already published to LinkedIn.",
                "idempotent": True,
            }

    post_id = _post_id_for_run(payload.run_id)
    controller_action = {
        "post": "approved",
        "regenerate": "regenerated",
        "reject": "rejected",
    }[payload.action]
    feedback_payload = {
        "post_id": post_id,
        "run_id": payload.run_id,
        "action": controller_action,
        "rating": payload.rating,
        "feedback": payload.notes,
    }

    # New pipeline runs are owned by the controller.  Move them through the
    # durable state machine before publishing, rather than only changing the
    # legacy dashboard row.
    if post_id and settings.controller_url:
        try:
            await _controller_request("/telegram/callback", feedback_payload)
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    if payload.action == "post":
        try:
            published = await publish_linkedin_post(run_id=payload.run_id)
        except PublishError as exc:
            _update_legacy_monitor(
                payload.run_id,
                status="PUBLISH_FAILED",
                stage="PUBLISHED",
                action="APPROVED",
                error=str(exc),
            )
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        controller_sync_error = None
        if post_id and settings.controller_url:
            try:
                await _controller_request(
                    "/linkedin/posted",
                    {
                        "post_id": post_id,
                        "linkedin_status": "PUBLISHED",
                        "posted_at": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except RuntimeError as exc:
                # LinkedIn has already accepted the post. Keep the successful
                # publish result and expose the controller sync issue for retry.
                controller_sync_error = str(exc)
                logger.exception("LinkedIn posted callback failed for run %s", payload.run_id)

        _update_legacy_monitor(
            payload.run_id,
            status="PUBLISHED",
            stage="PUBLISHED",
            action="POSTED",
            error=controller_sync_error,
        )
        return {
            "success": True,
            "action": payload.action,
            "message": "Draft published to LinkedIn.",
            "publish": published,
            "controller_sync_error": controller_sync_error,
        }

    if post_id and settings.controller_url:
        # The controller has already persisted the regeneration/rejection.
        return {
            "success": True,
            "action": payload.action,
            "message": "Revision requested with feedback notes." if payload.action == "regenerate" else "Draft rejected and cancelled.",
        }

    # Backward-compatible handling for legacy runs created before the durable
    # post_pipeline_state row existed.
    if payload.action == "regenerate":
        _update_legacy_monitor(payload.run_id, status="REVISION_REQUESTED", stage="DRAFTING", action="REGENERATE", error=None)
        msg = "Revision requested with feedback notes."
    else:
        _update_legacy_monitor(payload.run_id, status="REJECTED", stage="CANCELLED", action="REJECT", error=None)
        msg = "Draft rejected and cancelled."
    return {"success": True, "action": payload.action, "message": msg}


class DraftDeliveryRequest(BaseModel):
    run_id: Optional[int] = None
    topic: Optional[str] = None
    body: Optional[str] = None


@app.post("/telegram/draft")
async def deliver_draft(payload: DraftDeliveryRequest):
    from app.connector.telegram.chat_handler import send_draft_for_review

    res = await send_draft_for_review(
        run_id=payload.run_id or 1,
        topic=payload.topic,
        draft_body=payload.body,
    )
    return res
