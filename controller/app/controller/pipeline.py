"""Controller-side pipeline state machine and service callbacks."""

import logging
from datetime import datetime
from typing import Any, Dict, Literal, Optional, Tuple
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import AliasChoices, BaseModel, Field, model_validator
from sqlalchemy import text

from app.core.config import settings
from app.core.db import SessionLocal


logger = logging.getLogger(__name__)
router = APIRouter(tags=["pipeline"])

PipelineState = Literal[
    "generating", "ready", "awaiting_approval", "regenerating",
    "approved", "posted", "rejected", "failed",
]

STATE_TO_MONITOR_STATUS = {
    "generating": ("GENERATING", "TOPIC"),
    "ready": ("READY", "REVIEW_IMAGE"),
    "awaiting_approval": ("AWAITING_APPROVAL", "REVIEW_IMAGE"),
    "regenerating": ("REGENERATING", "DRAFT"),
    "approved": ("APPROVED", "REVIEW_IMAGE"),
    "posted": ("POSTED", "PUBLISHED"),
    "rejected": ("REJECTED", "CANCELLED"),
    "failed": ("FAILED", "FAILED"),
}

STEP_TO_DISPLAY_STAGE = {
    "topic": "TOPIC",
    "research": "RESEARCH",
    "ranking": "RESEARCH",
    "draft": "DRAFT",
    "image": "REVIEW_IMAGE",
}

ALLOWED_TRANSITIONS: Dict[str, set[str]] = {
    "generating": {"ready", "failed"},
    "ready": {"awaiting_approval", "failed"},
    "awaiting_approval": {"regenerating", "approved", "rejected"},
    "regenerating": {"ready", "awaiting_approval", "failed"},
    "approved": {"posted"},
    "posted": set(),
    "rejected": set(),
    "failed": set(),
}


class PipelineError(RuntimeError):
    """Expected pipeline failure that can be returned as an HTTP error."""


class ReadyRequest(BaseModel):
    post_id: UUID
    status: Literal["ready", "failed"]


class ProgressRequest(BaseModel):
    post_id: UUID
    step: Literal["topic", "research", "ranking", "draft", "image"]
    status: Literal["running", "done", "failed"]
    error: Optional[str] = Field(default=None, max_length=4000)


class FeedbackRequest(BaseModel):
    post_id: Optional[UUID] = None
    run_id: Optional[int] = Field(default=None, ge=1)
    action: Literal[
        "approved", "post", "regenerated", "regenerate", "rejected", "reject"
    ]
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    feedback: Optional[str] = Field(
        default=None,
        max_length=4000,
        validation_alias=AliasChoices("feedback", "feedback_text", "notes"),
    )

    @model_validator(mode="after")
    def require_identifier(self) -> "FeedbackRequest":
        if self.post_id is None and self.run_id is None:
            raise ValueError("post_id or run_id is required")
        return self


class LinkedInPostedRequest(BaseModel):
    post_id: UUID
    linkedin_status: str = Field(min_length=1, max_length=50)
    posted_at: datetime


def _log(level: str, message: str, post_id: UUID, **fields: Any) -> None:
    getattr(logger, level)(message, extra={"post_id": str(post_id), **fields})


def _monitor_values(state: str) -> Tuple[str, str]:
    return STATE_TO_MONITOR_STATUS[state]


def validate_transition(current: str, target: str) -> None:
    """Raise when a post cannot move from ``current`` to ``target``."""
    if current == target:
        return
    if target not in ALLOWED_TRANSITIONS.get(current, set()):
        raise PipelineError(f"Invalid state transition: {current} -> {target}.")


def _ensure_state(post_id: UUID, initial_state: PipelineState = "generating") -> Dict[str, Any]:
    """Create a durable state row and its legacy dashboard monitor row if absent."""
    with SessionLocal.begin() as db:
        row = db.execute(
            text("""
                SELECT post_id, state, monitor_id, draft_id, topic, error,
                       created_at, updated_at
                FROM post_pipeline_state
                WHERE post_id = :post_id
                FOR UPDATE
            """),
            {"post_id": post_id},
        ).mappings().first()
        if row:
            return dict(row)

        monitor_status, current_stage = _monitor_values(initial_state)
        monitor = db.execute(
            text("""
                INSERT INTO pipeline_monitor (topic, status, current_stage)
                VALUES (:topic, :status, :current_stage)
                RETURNING id
            """),
            {"topic": "", "status": monitor_status, "current_stage": current_stage},
        ).first()
        monitor_id = monitor[0] if monitor else None

        row = db.execute(
            text("""
                INSERT INTO post_pipeline_state (post_id, state, monitor_id)
                VALUES (:post_id, :state, :monitor_id)
                RETURNING post_id, state, monitor_id, draft_id, topic, error,
                          created_at, updated_at
            """),
            {"post_id": post_id, "state": initial_state, "monitor_id": monitor_id},
        ).mappings().one()
        return dict(row)


def _get_state(post_id: UUID) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT post_id, state, monitor_id, draft_id, topic, error,
                       created_at, updated_at
                FROM post_pipeline_state WHERE post_id = :post_id
            """),
            {"post_id": post_id},
        ).mappings().first()
    return dict(row) if row else None


def _state_for_run_id(run_id: int) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT s.post_id, s.state, s.monitor_id, s.draft_id, s.topic,
                       s.error, s.created_at, s.updated_at
                FROM post_pipeline_state s WHERE s.monitor_id = :run_id
            """),
            {"run_id": run_id},
        ).mappings().first()
    return dict(row) if row else None


def _transition(post_id: UUID, target: PipelineState, *, force: bool = False) -> Dict[str, Any]:
    with SessionLocal.begin() as db:
        row = db.execute(
            text("""
                SELECT post_id, state, monitor_id, draft_id, topic, error,
                       created_at, updated_at
                FROM post_pipeline_state WHERE post_id = :post_id FOR UPDATE
            """),
            {"post_id": post_id},
        ).mappings().first()
        if not row:
            raise PipelineError("Pipeline state was not found.")

        current = row["state"]
        if current == target:
            return dict(row)
        if not force:
            validate_transition(current, target)

        db.execute(
            text("""
                UPDATE post_pipeline_state
                SET state = :state, error = NULL, updated_at = NOW()
                WHERE post_id = :post_id
            """),
            {"post_id": post_id, "state": target},
        )
        monitor_status, current_stage = _monitor_values(target)
        db.execute(
            text("""
                UPDATE pipeline_monitor
                SET status = :status, current_stage = :current_stage,
                    updated_on = NOW()
                WHERE id = :monitor_id
            """),
            {
                "monitor_id": row["monitor_id"],
                "status": monitor_status,
                "current_stage": current_stage,
            },
        )
        updated = db.execute(
            text("""
                SELECT post_id, state, monitor_id, draft_id, topic, error,
                       created_at, updated_at
                FROM post_pipeline_state WHERE post_id = :post_id
            """),
            {"post_id": post_id},
        ).mappings().one()
    return dict(updated)


def _set_state_error(post_id: UUID, error: str) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE post_pipeline_state
                SET error = :error, updated_at = NOW()
                WHERE post_id = :post_id
            """),
            {"post_id": post_id, "error": error[:4000]},
        )
        db.execute(
            text("""
                UPDATE pipeline_monitor
                SET error_message = :error, updated_on = NOW()
                WHERE id = (
                    SELECT monitor_id
                    FROM post_pipeline_state
                    WHERE post_id = :post_id
                )
            """),
            {"post_id": post_id, "error": error[:4000]},
        )


def _load_draft(created_at: Any) -> Dict[str, Any]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT d.id, d.draft, c.topic
                FROM linkedin_drafts d
                LEFT JOIN current_topics c ON c.topic_id = d.topic_id
                WHERE d.created_at >= :created_at
                ORDER BY d.created_at DESC
                LIMIT 1
            """),
            {"created_at": created_at},
        ).mappings().first()
    if not row:
        return {"draft_id": None, "topic": "", "body": ""}
    draft = row["draft"] or {}
    body = draft.get("full_post", "") if isinstance(draft, dict) else str(draft)
    return {"draft_id": row["id"], "topic": row["topic"] or "", "body": body}


def _record_draft_metadata(post_id: UUID, draft: Dict[str, Any]) -> None:
    with SessionLocal.begin() as db:
        state = db.execute(
            text("SELECT monitor_id FROM post_pipeline_state WHERE post_id = :post_id"),
            {"post_id": post_id},
        ).mappings().one()
        db.execute(
            text("""
                UPDATE post_pipeline_state
                SET draft_id = :draft_id, topic = :topic, updated_at = NOW()
                WHERE post_id = :post_id
            """),
            {
                "post_id": post_id,
                "draft_id": draft["draft_id"],
                "topic": draft["topic"],
            },
        )
        db.execute(
            text("""
                UPDATE pipeline_monitor
                SET topic = :topic, draft_post = :body, updated_on = NOW()
                WHERE id = :monitor_id
            """),
            {
                "monitor_id": state["monitor_id"],
                "topic": draft["topic"],
                "body": draft["body"],
            },
        )


async def _call_service(base_url: str, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(f"{base_url.rstrip('/')}{path}", json=payload)
    except httpx.HTTPError as exc:
        raise PipelineError(f"Could not reach service at {base_url}.") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise PipelineError("The service returned invalid JSON.") from exc
    if not response.is_success:
        raise PipelineError(data.get("detail", f"Service returned HTTP {response.status_code}."))
    return data


async def start() -> Dict[str, Any]:
    """Ask LLM to start a post, then create its controller state."""
    data = await _call_service(settings.llm_url, "/newpost", {})
    try:
        post_id = UUID(str(data["post_id"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise PipelineError("LLM did not return a valid post_id.") from exc
    state = _ensure_state(post_id, "generating")
    _log("info", "pipeline_started", post_id, state=state["state"])
    return {"status": "accepted", "post_id": str(post_id), "state": state["state"]}


async def handle_ready(request: ReadyRequest) -> Dict[str, Any]:
    post_id = request.post_id
    state = _ensure_state(post_id, "generating")
    if request.status == "failed":
        if state["state"] not in {"failed", "rejected", "posted"}:
            _transition(post_id, "failed")
        _log("error", "pipeline_generation_failed", post_id)
        return {"status": "failed", "post_id": str(post_id), "state": "failed"}
    if state["state"] in {"awaiting_approval", "approved", "posted", "rejected"}:
        return {"status": "ready", "post_id": str(post_id), "state": state["state"], "idempotent": True}
    if state["state"] in {"generating", "regenerating"}:
        _transition(post_id, "ready")
        state = _get_state(post_id) or state
    if state["state"] != "ready":
        raise PipelineError(f"Cannot deliver a post from state {state['state']}.")

    draft = _load_draft(state["created_at"])
    _record_draft_metadata(post_id, draft)
    monitor = _get_state(post_id)
    if not monitor or not monitor.get("monitor_id"):
        raise PipelineError("Pipeline monitor row is missing.")
    # The connector returns a JSON delivery result.  A Telegram failure is
    # currently represented as HTTP 200 with ``success: false`` (for example
    # when no verified bot configuration exists), so checking only the HTTP
    # status would incorrectly move the pipeline to awaiting_approval.
    delivery = await _call_service(
        settings.connector_url,
        "/telegram/draft",
        {"run_id": monitor["monitor_id"], "topic": draft["topic"], "body": draft["body"]},
    )
    if delivery.get("success") is not True:
        error = str(delivery.get("error") or "Connector did not deliver the Telegram message.")
        _transition(post_id, "failed")
        _set_state_error(post_id, error)
        _log("error", "telegram_delivery_failed", post_id, error=error)
        raise PipelineError(error)
    _transition(post_id, "awaiting_approval")
    _log("info", "telegram_review_requested", post_id, monitor_id=monitor["monitor_id"])
    return {"status": "ready", "post_id": str(post_id), "state": "awaiting_approval"}


async def handle_progress(request: ProgressRequest) -> Dict[str, Any]:
    """Update the dashboard stage while the LLM orchestrator is running."""
    post_id = request.post_id
    state = _ensure_state(post_id, "generating")
    if state["state"] in {"ready", "awaiting_approval", "approved", "posted", "rejected"}:
        return {
            "status": "ignored",
            "post_id": str(post_id),
            "state": state["state"],
            "current_stage": "READY",
        }

    stage = STEP_TO_DISPLAY_STAGE[request.step]
    monitor_id = state.get("monitor_id")
    if request.status == "failed":
        error = request.error or f"LLM step failed: {request.step}"
        if state["state"] not in {"failed", "rejected", "posted"}:
            _transition(post_id, "failed")
            _set_state_error(post_id, error)
        return {
            "status": "failed",
            "post_id": str(post_id),
            "state": "failed",
            "current_stage": "FAILED",
            "error": error,
        }

    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE pipeline_monitor
                SET status = :status, current_stage = :current_stage,
                    updated_on = NOW()
                WHERE id = :monitor_id
            """),
            {
                "monitor_id": monitor_id,
                "status": "REGENERATING" if state["state"] == "regenerating" else "GENERATING",
                "current_stage": stage,
            },
        )
        db.execute(
            text("""
                UPDATE post_pipeline_state
                SET updated_at = NOW()
                WHERE post_id = :post_id
            """),
            {"post_id": post_id},
        )
    return {
        "status": "accepted",
        "post_id": str(post_id),
        "state": state["state"],
        "current_stage": stage,
    }


def _resolve_feedback_post_id(request: FeedbackRequest) -> UUID:
    if request.post_id:
        return request.post_id
    state = _state_for_run_id(request.run_id or 0)
    if not state:
        raise PipelineError("No post is associated with the supplied run_id.")
    return state["post_id"]


def _normalized_action(action: str) -> str:
    return {
        "post": "approved", "approved": "approved",
        "regenerate": "regenerated", "regenerated": "regenerated",
        "reject": "rejected", "rejected": "rejected",
    }[action]


def _store_feedback(post_id: UUID, request: FeedbackRequest, action: str) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO post_feedback (id, post_id, rating, feedback_text, action)
                VALUES (:id, :post_id, :rating, :feedback_text, :action)
            """),
            {
                "id": uuid4(), "post_id": post_id, "rating": request.rating,
                "feedback_text": request.feedback, "action": action,
            },
        )


async def handle_feedback(request: FeedbackRequest) -> Dict[str, Any]:
    post_id = _resolve_feedback_post_id(request)
    action = _normalized_action(request.action)
    target: PipelineState = {
        "approved": "approved", "regenerated": "regenerating", "rejected": "rejected",
    }[action]  # type: ignore[assignment]
    state = _get_state(post_id)
    if not state:
        raise PipelineError("Pipeline state was not found.")
    current = state["state"]
    if current == target:
        return {"status": "accepted", "post_id": str(post_id), "state": current, "idempotent": True}
    if current != "awaiting_approval":
        raise PipelineError(f"Feedback is not valid while the post is in state {current}.")

    _store_feedback(post_id, request, action)
    _transition(post_id, target)
    if target == "regenerating":
        try:
            await _call_service(
                settings.llm_url,
                "/regenerate",
                {"post_id": str(post_id), "rating": request.rating, "feedback": request.feedback},
            )
        except PipelineError as exc:
            _set_state_error(post_id, str(exc))
            _transition(post_id, "awaiting_approval", force=True)
            raise
    _log("info", "feedback_processed", post_id, action=action, state=target)
    return {"status": "accepted", "post_id": str(post_id), "state": target}


async def handle_linkedin_posted(request: LinkedInPostedRequest) -> Dict[str, Any]:
    post_id = request.post_id
    state = _get_state(post_id)
    if not state:
        raise PipelineError("Pipeline state was not found.")
    if state["state"] == "posted":
        return {"status": "posted", "post_id": str(post_id), "state": "posted", "idempotent": True}
    if state["state"] != "approved":
        raise PipelineError(f"LinkedIn cannot be marked posted from state {state['state']}.")

    next_time = await _call_service(
        settings.llm_url,
        "/nextposttime",
        {
            "post_id": str(post_id),
            "linkedin_status": request.linkedin_status,
            "posted_at": request.posted_at.isoformat(),
        },
    )
    _transition(post_id, "posted")
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO post_history
                    (post_id, topic, format, posted_to_linkedin, posted_at, liked)
                VALUES (:post_id, :topic, :format, TRUE, :posted_at, FALSE)
                ON CONFLICT (post_id) DO UPDATE SET
                    topic = EXCLUDED.topic, posted_to_linkedin = TRUE,
                    posted_at = EXCLUDED.posted_at
            """),
            {
                "post_id": post_id, "topic": state.get("topic") or "",
                "format": "linkedin_text_image", "posted_at": request.posted_at,
            },
        )
    _log("info", "linkedin_post_recorded", post_id, next_run_at=next_time.get("next_run_at"))
    return {
        "status": "posted", "post_id": str(post_id), "state": "posted",
        "next_run_at": next_time.get("next_run_at"),
    }


def _http_error(exc: PipelineError) -> HTTPException:
    message = str(exc)
    if (message.startswith("Invalid state") or "not valid while" in message
            or "cannot be marked" in message):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)
    if "not found" in message.lower() or "associated" in message.lower():
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=message)
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=message)


@router.post("/pipeline/start", status_code=status.HTTP_202_ACCEPTED)
async def start_pipeline() -> Dict[str, Any]:
    try:
        return await start()
    except PipelineError as exc:
        raise _http_error(exc) from exc


@router.post("/ready")
async def ready(request: ReadyRequest) -> Dict[str, Any]:
    try:
        return await handle_ready(request)
    except PipelineError as exc:
        raise _http_error(exc) from exc


@router.post("/progress")
async def progress(request: ProgressRequest) -> Dict[str, Any]:
    try:
        return await handle_progress(request)
    except PipelineError as exc:
        raise _http_error(exc) from exc


@router.post("/telegram/callback")
async def telegram_callback(request: FeedbackRequest) -> Dict[str, Any]:
    try:
        return await handle_feedback(request)
    except PipelineError as exc:
        raise _http_error(exc) from exc


@router.post("/linkedin/posted")
async def linkedin_posted(request: LinkedInPostedRequest) -> Dict[str, Any]:
    try:
        return await handle_linkedin_posted(request)
    except PipelineError as exc:
        raise _http_error(exc) from exc
