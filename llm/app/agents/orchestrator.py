import json
import logging
from datetime import date
from typing import Any, Dict, List, Literal, Optional, Union
from uuid import UUID

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


logger = logging.getLogger(__name__)
StepName = Literal["topic", "research", "ranking", "draft", "image"]
TriggerName = Literal["new", "regenerate", "posted"]

# The controller dashboard intentionally exposes four user-facing stages.
# Ranking is part of research, and image generation is part of review/image.
DISPLAY_STAGE = {
    "topic": "TOPIC",
    "research": "RESEARCH",
    "ranking": "RESEARCH",
    "draft": "DRAFT",
    "image": "REVIEW_IMAGE",
}


class ExecutionPlanInput(BaseModel):
    plan_id: UUID
    post_id: UUID
    trigger: TriggerName
    steps: List[StepName] = Field(min_length=1)
    reason: str
    params: Dict[str, Any] = Field(default_factory=dict)


class OrchestrationResult(BaseModel):
    post_id: UUID
    plan_id: UUID
    status: Literal["ready", "failed"]
    completed_steps: List[str]
    failed_step: Optional[str] = None
    error: Optional[str] = None
    controller_notified: bool = False
    outputs: Dict[str, Any] = Field(default_factory=dict)


def _log(level: str, message: str, post_id: UUID, **fields: Any) -> None:
    getattr(logger, level)(message, extra={"post_id": str(post_id), **fields})


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _initialize_step_runs(plan: ExecutionPlanInput) -> None:
    with SessionLocal.begin() as db:
        for step in plan.steps:
            db.execute(
                text("""
                    INSERT INTO step_runs (plan_id, step, status, error, started_at, ended_at, attempt)
                    VALUES (:plan_id, :step, 'pending', NULL, NULL, NULL, 0)
                    ON CONFLICT (plan_id, step) DO UPDATE SET
                        status = 'pending',
                        error = NULL,
                        started_at = NULL,
                        ended_at = NULL,
                        attempt = 0
                """),
                {"plan_id": plan.plan_id, "step": step},
            )


def _mark_step_running(plan_id: UUID, step: str, attempt: int) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE step_runs
                SET status = 'running',
                    error = NULL,
                    started_at = NOW(),
                    ended_at = NULL,
                    attempt = :attempt
                WHERE plan_id = :plan_id AND step = :step
            """),
            {"plan_id": plan_id, "step": step, "attempt": attempt},
        )


def _mark_step_done(plan_id: UUID, step: str) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE step_runs
                SET status = 'done', ended_at = NOW()
                WHERE plan_id = :plan_id AND step = :step
            """),
            {"plan_id": plan_id, "step": step},
        )


def _mark_step_failed(plan_id: UUID, step: str, error: str) -> None:
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE step_runs
                SET status = 'failed', error = :error, ended_at = NOW()
                WHERE plan_id = :plan_id AND step = :step
            """),
            {"plan_id": plan_id, "step": step, "error": error[:4000]},
        )


def _load_topic_for_draft(params: Dict[str, Any]) -> tuple[Dict[str, Any], UUID]:
    with SessionLocal() as db:
        rows = db.execute(
            text("""
                SELECT topic_id, topic, headline, summary, career_relevance, research_keywords
                FROM current_topics
                WHERE topic_date = :today
                  AND (research_status = 'VERIFIED' OR research_status IS NULL)
                ORDER BY post_rank NULLS LAST, created_on DESC
                LIMIT 5
            """),
            {"today": date.today()},
        ).mappings().all()

    if not rows:
        raise RuntimeError("No current topic is available for the draft step.")

    excluded = {str(topic) for topic in params.get("exclude_topics", [])}
    eligible = [row for row in rows if row["topic"] not in excluded]
    if not eligible:
        raise RuntimeError("No alternate ranked topic is available for the draft step.")
    selected = eligible[0]
    topic = {
        "topic": selected["topic"],
        "headline": selected["headline"],
        "summary": selected["summary"],
        "career_relevance": selected["career_relevance"],
        "research_keywords": selected["research_keywords"] or "",
    }
    return topic, selected["topic_id"]


async def _run_step(step: StepName, plan: ExecutionPlanInput) -> Any:
    if step == "topic":
        from app.agents.topic import generate_current_topics

        return await generate_current_topics()
    if step == "research":
        from app.agents.research import research_current_topics

        return await research_current_topics()
    if step == "ranking":
        from app.agents.ranking import rank_current_topics

        return await rank_current_topics()
    if step == "draft":
        from app.agents.draftgen import generate_draft

        topic, topic_id = _load_topic_for_draft(plan.params)
        return await generate_draft(topic_info=topic, topic_id=topic_id)
    if step == "image":
        from app.agents.image import generate_image

        topic, topic_id = _load_topic_for_draft(plan.params)
        return await generate_image(description=topic, topic_id=topic_id)
    raise ValueError(f"Unsupported orchestration step: {step}")


async def _notify_controller(post_id: UUID, status: str, runtime_settings: Settings) -> bool:
    if not runtime_settings.controller_url:
        _log("warning", "controller_url_not_configured", post_id)
        return False
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{runtime_settings.controller_url.rstrip('/')}/ready",
                json={"post_id": str(post_id), "status": status},
            )
        if not response.is_success:
            _log("error", "controller_ready_failed", post_id, status_code=response.status_code)
            return False
        return True
    except httpx.HTTPError as exc:
        _log("error", "controller_ready_unreachable", post_id, error=str(exc))
        return False


async def _notify_controller_progress(
    post_id: UUID,
    step: StepName,
    progress_status: str,
    runtime_settings: Settings,
    error: Optional[str] = None,
) -> bool:
    """Publish the active strategy step so the controller UI is truthful."""
    if not runtime_settings.controller_url:
        return False
    payload = {
        "post_id": str(post_id),
        "step": step,
        "status": progress_status,
        "error": error,
    }
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{runtime_settings.controller_url.rstrip('/')}/progress",
                json=payload,
            )
        if not response.is_success:
            _log(
                "warning",
                "controller_progress_failed",
                post_id,
                step=step,
                status_code=response.status_code,
            )
            return False
        return True
    except httpx.HTTPError as exc:
        _log("warning", "controller_progress_unreachable", post_id, step=step, error=str(exc))
        return False


async def run(plan: Union[ExecutionPlanInput, Dict[str, Any]]) -> Dict[str, Any]:
    """Execute the supplied strategy plan sequentially with one retry per step."""
    execution_plan = (
        plan if isinstance(plan, ExecutionPlanInput)
        else ExecutionPlanInput.model_validate(plan)
    )
    runtime_settings = Settings()
    _initialize_step_runs(execution_plan)

    outputs: Dict[str, Any] = {}
    completed_steps: List[str] = []
    for step in execution_plan.steps:
        last_error: Optional[str] = None
        await _notify_controller_progress(
            execution_plan.post_id,
            step,
            "running",
            runtime_settings,
        )
        for attempt in (1, 2):
            _mark_step_running(execution_plan.plan_id, step, attempt)
            _log("info", "orchestrator_step_started", execution_plan.post_id, step=step, attempt=attempt)
            try:
                outputs[step] = _json_safe(await _run_step(step, execution_plan))
                _mark_step_done(execution_plan.plan_id, step)
                completed_steps.append(step)
                _log("info", "orchestrator_step_done", execution_plan.post_id, step=step, attempt=attempt)
                last_error = None
                break
            except Exception as exc:
                last_error = str(exc)
                _log(
                    "exception" if attempt == 2 else "warning",
                    "orchestrator_step_failed",
                    execution_plan.post_id,
                    step=step,
                    attempt=attempt,
                    error=last_error,
                )

        if last_error is not None:
            _mark_step_failed(execution_plan.plan_id, step, last_error)
            await _notify_controller_progress(
                execution_plan.post_id,
                step,
                "failed",
                runtime_settings,
                error=last_error,
            )
            notified = await _notify_controller(execution_plan.post_id, "failed", runtime_settings)
            result = OrchestrationResult(
                post_id=execution_plan.post_id,
                plan_id=execution_plan.plan_id,
                status="failed",
                completed_steps=completed_steps,
                failed_step=step,
                error=last_error,
                controller_notified=notified,
                outputs=outputs,
            )
            return result.model_dump(mode="json")

    notified = await _notify_controller(execution_plan.post_id, "ready", runtime_settings)
    result = OrchestrationResult(
        post_id=execution_plan.post_id,
        plan_id=execution_plan.plan_id,
        status="ready",
        completed_steps=completed_steps,
        controller_notified=notified,
        outputs=outputs,
    )
    return result.model_dump(mode="json")


async def execute_plan(plan: Union[ExecutionPlanInput, Dict[str, Any]]) -> Dict[str, Any]:
    """Explicit alias for callers that want to distinguish execution from planning."""
    return await run(plan)
