import json
from typing import Any, Optional, Union
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


DRAFT_PROMPT = """You are a LinkedIn content writer for software engineers. Write a draft post from the topic info provided, in a professional, informative, human tone that feels like it comes from someone in the engineering field.

INPUT:
<topic_info>
{{TOPIC_INFO}}
</topic_info>

STRUCTURE (follow this order):

1. Hook: 1-2 lines. A surprising fact, question, or strong statement.
2. Context: the problem or recent development.
3. Key insights: 3-5 bullet points, one short line each.
4. Practical impact: why it matters to developers or the IT industry.
5. Personal perspective: one meaningful, honest observation.
6. Closing: a thought-provoking question that invites comments.

RULES:

- Length: 150-250 words total.
- Paragraphs: 1-3 lines each, with a blank line between them.
- Hashtags: 5-8 relevant ones, at the end.
- Use only facts from the topic info. Do not invent stats, quotes, or claims.
- No buzzword filler, no clickbait, no more than 2 emojis (none is fine).
- Plain text only inside "full_post" (no markdown), using "•" for bullets.

OUTPUT: Return ONLY valid JSON, no extra text or code fences:
{
"hook": "string",
"context": "string",
"key_insights": ["string", "string", "string"],
"practical_impact": "string",
"personal_perspective": "string",
"closing_question": "string",
"hashtags": ["#tag1", "#tag2"],
"full_post": "the complete post, ready to copy, with line breaks as \\n",
"word_count": 0
}
"""


class DraftOutput(BaseModel):
    hook: str
    context: str
    key_insights: list[str] = Field(min_length=3, max_length=5)
    practical_impact: str
    personal_perspective: str
    closing_question: str
    hashtags: list[str] = Field(min_length=5, max_length=8)
    full_post: str
    word_count: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_and_normalize(self):
        if any(not hashtag.strip().startswith("#") for hashtag in self.hashtags):
            raise ValueError("Every hashtag must start with #")

        actual_word_count = len(self.full_post.split())
        if not 150 <= actual_word_count <= 250:
            raise ValueError("full_post must contain between 150 and 250 words")
        self.word_count = actual_word_count
        return self


def extract_json_object(content: list[dict[str, Any]]) -> dict[str, Any]:
    response_text = "\n".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    ).strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    start = response_text.find("{")
    end = response_text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Claude did not return draft JSON.")
    parsed = json.loads(response_text[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Claude draft response must be a JSON object.")
    return parsed


def store_draft(
    draft: DraftOutput,
    topic_id: Optional[Union[UUID, str]] = None,
    post_status: str = "DRAFT",
) -> UUID:
    draft_id = uuid4()
    normalized_topic_id = UUID(str(topic_id)) if topic_id else None
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO linkedin_drafts (id, topic_id, draft, post_status)
                VALUES (:id, :topic_id, CAST(:draft AS jsonb), :post_status)
            """),
            {
                "id": draft_id,
                "topic_id": normalized_topic_id,
                "draft": json.dumps(draft.model_dump()),
                "post_status": post_status.strip().upper() or "DRAFT",
            },
        )
    return draft_id


async def generate_draft(
    topic_info: Any,
    topic_id: Optional[Union[UUID, str]] = None,
    post_status: str = "DRAFT",
) -> dict[str, Any]:
    """Generate and persist one LinkedIn draft from caller-provided topic information."""
    runtime_settings = Settings()
    if not runtime_settings.anthropic_api_key:
        raise ValueError("Save a Claude API key before generating a draft.")

    prompt = DRAFT_PROMPT.replace("{{TOPIC_INFO}}", json.dumps(topic_info, ensure_ascii=False))
    headers = {
        "x-api-key": runtime_settings.anthropic_api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if runtime_settings.anthropic_workspace_id:
        headers["anthropic-workspace-id"] = runtime_settings.anthropic_workspace_id

    payload = {
        "model": runtime_settings.claude_model,
        "max_tokens": 1500,
        "messages": [{"role": "user", "content": prompt}],
    }
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the Claude API.") from exc

    if not response.is_success:
        try:
            detail = response.json().get("error", {}).get("message", "Claude API request failed.")
        except ValueError:
            detail = "Claude API request failed."
        raise RuntimeError(detail)

    try:
        draft = DraftOutput.model_validate(extract_json_object(response.json().get("content", [])))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Claude returned invalid draft data: {exc}") from exc

    draft_id = store_draft(draft, topic_id=topic_id, post_status=post_status)
    return {
        "id": str(draft_id),
        "topic_id": str(topic_id) if topic_id else None,
        "draft": draft.model_dump(),
        "post_status": post_status.strip().upper() or "DRAFT",
    }
