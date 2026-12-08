import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Union
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


logger = logging.getLogger(__name__)

StepName = Literal["topic", "research", "ranking", "draft", "image"]
TriggerName = Literal["new", "regenerate", "posted"]
IntentName = Literal["image_only", "draft_only", "other_topic", "new_topics", "full_restart"]

FULL_SEQUENCE: List[str] = ["topic", "research", "ranking", "draft", "image"]

CLASSIFIER_PROMPT = """You classify feedback for a LinkedIn post regeneration workflow.

Choose exactly one intent:
- image_only: only the image/visual should change; the draft wording is fine.
- draft_only: the draft wording, tone, hook, length, or structure should change; the image is fine.
- other_topic: use another topic from the existing ranked topics; do not generate new topics.
- new_topics: generate a new set of topics before drafting.
- full_restart: rebuild the complete post from the beginning.

Return ONLY valid JSON:
{"intent":"image_only|draft_only|other_topic|new_topics|full_restart","image_is_fine":true}

Incoming rating: {{RATING}}
Incoming feedback: {{FEEDBACK}}
Recent feedback history:
{{FEEDBACK_HISTORY}}
Recent post history:
{{POST_HISTORY}}
"""


class StrategyContext(BaseModel):
    trigger: TriggerName
    post_id: Optional[UUID] = None
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    feedback: Optional[str] = None


class IntentClassification(BaseModel):
    intent: IntentName
    image_is_fine: bool = False


class ExecutionPlan(BaseModel):
    steps: List[StepName]
    reason: str
    params: Dict[str, Any] = Field(default_factory=dict)
    plan_id: UUID
    post_id: UUID
    trigger: TriggerName

    @field_validator("steps")
    @classmethod
    def validate_steps(cls, value: List[StepName]) -> List[StepName]:
        if not value:
            raise ValueError("A strategy plan must contain at least one step")
        return value


def _structured_log(level: str, message: str, post_id: UUID, **fields: Any) -> None:
    log_method = getattr(logger, level)
    log_method(message, extra={"post_id": str(post_id), **fields})


def _load_context(post_id: UUID) -> Dict[str, List[Dict[str, Any]]]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    with SessionLocal() as db:
        feedback_rows = db.execute(
            text("""
                SELECT rating, feedback_text, action, created_at
                FROM post_feedback
                WHERE post_id = :post_id
                  AND created_at >= :cutoff
                ORDER BY created_at DESC
                LIMIT 30
            """),
            {"post_id": post_id, "cutoff": cutoff},
        ).mappings().all()
        history_rows = db.execute(
            text("""
                SELECT post_id, topic, format, posted_to_linkedin, posted_at, liked
                FROM post_history
                WHERE posted_at IS NULL OR posted_at >= :cutoff
                ORDER BY posted_at DESC NULLS LAST
                LIMIT 30
            """),
            {"cutoff": cutoff},
        ).mappings().all()
    return {
        "feedback": [dict(row) for row in feedback_rows],
        "history": [dict(row) for row in history_rows],
    }


def _extract_json_object(content: List[Dict[str, Any]]) -> Dict[str, Any]:
    response_text = "\n".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    ).strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    start = response_text.find("{")
    end = response_text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Claude returned no JSON classification")
    parsed = json.loads(response_text[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Claude classification must be a JSON object")
    return parsed


async def _classify_intent(
    context: StrategyContext,
    history: Dict[str, List[Dict[str, Any]]],
    runtime_settings: Settings,
) -> Optional[IntentClassification]:
    if not runtime_settings.anthropic_api_key:
        return None

    prompt = (
        CLASSIFIER_PROMPT
        .replace("{{RATING}}", str(context.rating if context.rating is not None else "none"))
        .replace("{{FEEDBACK}}", context.feedback or "none")
        .replace("{{FEEDBACK_HISTORY}}", json.dumps(history["feedback"], default=str))
        .replace("{{POST_HISTORY}}", json.dumps(history["history"], default=str))
    )
    headers = {
        "x-api-key": runtime_settings.anthropic_api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if runtime_settings.anthropic_workspace_id:
        headers["anthropic-workspace-id"] = runtime_settings.anthropic_workspace_id

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json={
                    "model": runtime_settings.claude_model,
                    "max_tokens": 180,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
        if not response.is_success:
            return None
        payload = _extract_json_object(response.json().get("content", []))
        return IntentClassification.model_validate(payload)
    except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError, ValidationError):
        return None


def _rule_based_intent(context: StrategyContext) -> IntentClassification:
    if context.rating is not None and context.rating <= 2:
        return IntentClassification(intent="full_restart")
    return IntentClassification(intent="draft_only", image_is_fine=True)


def _map_intent(
    intent: IntentClassification,
    history: Dict[str, List[Dict[str, Any]]],
    context: StrategyContext,
) -> tuple[List[StepName], str, Dict[str, Any]]:
    params: Dict[str, Any] = {
        "rating": context.rating,
        "feedback": context.feedback,
    }
    if intent.intent == "image_only":
        return ["image"], "Feedback requests an image-only revision.", params
    if intent.intent == "draft_only":
        steps: List[StepName] = ["draft"]
        if not intent.image_is_fine:
            steps.append("image")
        return steps, "Feedback requests a draft revision while preserving the topic.", params
    if intent.intent == "other_topic":
        previous_topics = [
            row["topic"] for row in history["history"]
            if row.get("topic")
        ]
        params.update({
            "pick_next_ranked": True,
            "exclude_post_id": str(context.post_id) if context.post_id else None,
            "exclude_topics": list(dict.fromkeys(previous_topics)),
        })
        return ["draft", "image"], "Feedback requests another topic from the existing ranking.", params
    if intent.intent == "new_topics":
        return FULL_SEQUENCE.copy(), "Feedback requests a new topic set.", params
    return FULL_SEQUENCE.copy(), "Feedback requires a complete post restart.", params


def _persist_plan(
    context: StrategyContext,
    post_id: UUID,
    steps: List[StepName],
    reason: str,
    params: Dict[str, Any],
) -> UUID:
    plan_id = uuid4()
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO execution_plans
                    (id, post_id, trigger, steps, reason, params)
                VALUES
                    (:id, :post_id, :trigger, CAST(:steps AS jsonb), :reason, CAST(:params AS jsonb))
            """),
            {
                "id": plan_id,
                "post_id": post_id,
                "trigger": context.trigger,
                "steps": json.dumps(steps),
                "reason": reason,
                "params": json.dumps(params, default=str),
            },
        )
    return plan_id


async def run(ctx: Union[StrategyContext, Dict[str, Any]]) -> Dict[str, Any]:
    """Create, persist, and return an execution plan for the supplied trigger."""
    context = ctx if isinstance(ctx, StrategyContext) else StrategyContext.model_validate(ctx)
    post_id = context.post_id or uuid4()
    history = _load_context(post_id)
    runtime_settings = Settings()

    if context.trigger == "new":
        steps = FULL_SEQUENCE.copy()
        reason = "New post request requires the complete topic-to-image sequence."
        params = {
            "history_days": 30,
            "liked_formats": list(dict.fromkeys(
                row["format"] for row in history["history"]
                if row.get("liked") and row.get("format")
            )),
            "posted_formats": list(dict.fromkeys(
                row["format"] for row in history["history"]
                if row.get("posted_to_linkedin") and row.get("format")
            )),
            "recent_ratings": [
                row["rating"] for row in history["feedback"]
                if row.get("rating") is not None
            ],
        }
    elif context.trigger == "posted":
        steps = FULL_SEQUENCE.copy()
        reason = "The previous post was published; prepare the next post."
        params = {"history_days": 30}
    else:
        intent = await _classify_intent(context, history, runtime_settings)
        if intent is None:
            intent = _rule_based_intent(context)
            _structured_log("warning", "strategy_intent_fallback", post_id, trigger=context.trigger)
        steps, reason, params = _map_intent(intent, history, context)
        params["intent"] = intent.intent

    plan_id = _persist_plan(context, post_id, steps, reason, params)
    _structured_log(
        "info",
        "strategy_plan_created",
        post_id,
        plan_id=str(plan_id),
        trigger=context.trigger,
        steps=steps,
        reason=reason,
    )
    return ExecutionPlan(
        steps=steps,
        reason=reason,
        params=params,
        plan_id=plan_id,
        post_id=post_id,
        trigger=context.trigger,
    ).model_dump(mode="json")


async def create_plan(ctx: Union[StrategyContext, Dict[str, Any]]) -> Dict[str, Any]:
    """Named alias for callers that prefer an explicit strategy operation."""
    return await run(ctx)
