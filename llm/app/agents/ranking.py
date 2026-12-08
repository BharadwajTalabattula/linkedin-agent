import json
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


RANKING_PROMPT = """You are a LinkedIn content strategist. Rank today's verified topics by how well a post on each would perform today.

Inputs:
Profile (from linkedin_profile table):

- target_role: {{target_role}}
- linkedin_goal: {{linkedin_goal}}
- target_audience: {{target_audience}}

Topics (from current_topics, only research_status = 'VERIFIED' and topic_date = {{today}}):
{{rows}}

Score each topic from 1-10 on these 5 conditions:

1. Role fit: how closely it matches the target role
2. Goal fit: how well it supports the LinkedIn goal
3. Audience relevance: how much the target audience cares
4. Freshness: how new and fast-moving the story is today
5. Discussion potential: how likely it is to trigger comments, shares, and a clear personal opinion

Rules:

- Total score = sum of the 5 scores. Highest total gets rank 1.
- Break ties using Audience relevance, then Freshness.
- Every topic gets a unique rank (1 to N, no duplicates).
- Use only the given data. Don't add outside facts.

Output ONLY this JSON, nothing else:
[{"id": "topic_id", "post_rank": 1}, {"id": "topic_id", "post_rank": 2}]
"""


class RankedTopic(BaseModel):
    id: str
    post_rank: int = Field(ge=1, le=5)


def extract_json_array(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    response_text = "\n".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    ).strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    start = response_text.find("[")
    end = response_text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("Claude did not return ranking JSON.")
    parsed = json.loads(response_text[start:end + 1])
    if not isinstance(parsed, list):
        raise ValueError("Claude ranking response must be a JSON array.")
    return parsed


def load_profile_and_today_topics() -> tuple[dict[str, Any], list[dict[str, Any]], date]:
    today = date.today()
    with SessionLocal() as db:
        profile = db.execute(
            text("""
                SELECT target_role, linkedin_goal, target_audience
                FROM linkedin_profile
                ORDER BY updated_on DESC, created_on DESC
                LIMIT 1
            """)
        ).mappings().first()
        rows = db.execute(
            text("""
                SELECT topic_id AS id, topic, headline, research_keywords
                FROM current_topics
                WHERE topic_date = :today
                  AND research_status = 'VERIFIED'
                ORDER BY created_on DESC
                LIMIT 5
            """),
            {"today": today},
        ).mappings().all()

    if not profile:
        raise ValueError("Create a LinkedIn profile before ranking topics.")
    if not rows:
        raise ValueError("No verified current-day topics are available to rank.")
    return dict(profile), [dict(row) for row in rows], today


def validate_rankings(payload: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[RankedTopic]:
    try:
        rankings = [RankedTopic.model_validate(item) for item in payload]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Claude returned invalid ranking data: {exc}") from exc

    expected_ids = {str(row["id"]) for row in rows}
    returned_ids = [item.id for item in rankings]
    if (
        len(rankings) != len(rows)
        or set(returned_ids) != expected_ids
        or len(returned_ids) != len(set(returned_ids))
    ):
        raise ValueError("Claude must rank every provided topic exactly once.")

    expected_ranks = set(range(1, len(rows) + 1))
    if {item.post_rank for item in rankings} != expected_ranks:
        raise ValueError("Claude must return each unique rank from 1 through N.")
    return rankings


async def rank_current_topics() -> dict[str, Any]:
    runtime_settings = Settings()
    if not runtime_settings.anthropic_api_key:
        raise ValueError("Save a Claude API key before ranking topics.")

    profile, rows, today = load_profile_and_today_topics()
    prompt_rows = [
        {
            "id": str(row["id"]),
            "topic": row["topic"],
            "headline": row["headline"],
            "research_keywords": row["research_keywords"] or "",
        }
        for row in rows
    ]
    prompt = (
        RANKING_PROMPT
        .replace("{{target_role}}", profile.get("target_role") or "")
        .replace("{{linkedin_goal}}", profile.get("linkedin_goal") or "")
        .replace("{{target_audience}}", profile.get("target_audience") or "")
        .replace("{{today}}", today.isoformat())
        .replace("{{rows}}", json.dumps(prompt_rows))
    )

    headers = {
        "x-api-key": runtime_settings.anthropic_api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if runtime_settings.anthropic_workspace_id:
        headers["anthropic-workspace-id"] = runtime_settings.anthropic_workspace_id

    payload = {
        "model": runtime_settings.claude_model,
        "max_tokens": 500,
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
        rankings = validate_rankings(extract_json_array(response.json().get("content", [])), rows)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(str(exc)) from exc

    with SessionLocal.begin() as db:
        db.execute(
            text("""
                UPDATE current_topics
                SET post_rank = NULL,
                    updated_on = NOW()
                WHERE topic_date = :today
            """),
            {"today": today},
        )
        for ranking in rankings:
            db.execute(
                text("""
                    UPDATE current_topics
                    SET post_rank = :post_rank,
                        updated_on = NOW()
                    WHERE topic_id = CAST(:topic_id AS uuid)
                      AND topic_date = :today
                """),
                {
                    "post_rank": ranking.post_rank,
                    "topic_id": ranking.id,
                    "today": today,
                },
            )

    return {
        "topic_date": today.isoformat(),
        "count": len(rankings),
        "rankings": [
            {"id": ranking.id, "post_rank": ranking.post_rank}
            for ranking in sorted(rankings, key=lambda item: item.post_rank)
        ],
    }
