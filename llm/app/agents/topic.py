import json
from datetime import date
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


PROMPT_TEMPLATE = """You are a personalized tech news curator.

Inputs:

1. A user profile in JSON (role, skills, interests, experience, goals).
2. A fixed topic list.

Task: Use web search to find today's news. Pick the 5 topics from the list that have the most important news today, then return one top news item for each, favoring items relevant to the user's career. The news itself needn't match the profile's exact skills, but should be useful for someone on this career path.

Rules:

- Topics must come only from the given list. No new topics.
- 5 different topics, 1 news item each.
- Only real news from the last 24-48 hours. No invented headlines.
- No text outside the JSON.

Output (valid JSON only):
{
"date": "YYYY-MM-DD",
"news": [
{
"topic": "string (from list)",
"headline": "string",
"summary": "string (max 25 words)",
"career_relevance": "string (max 15 words)",
"source": "string (URL)"
}
]
}

Topic list:
{{TOPICS_JSON}}

Profile:
{{PROFILE_JSON}}
"""


class GeneratedNewsItem(BaseModel):
    topic: str
    headline: str
    summary: str
    career_relevance: str
    source: str

    @field_validator("summary")
    @classmethod
    def validate_summary_length(cls, value: str) -> str:
        if len(value.split()) > 25:
            raise ValueError("summary must contain at most 25 words")
        return value

    @field_validator("career_relevance")
    @classmethod
    def validate_career_relevance_length(cls, value: str) -> str:
        if len(value.split()) > 15:
            raise ValueError("career_relevance must contain at most 15 words")
        return value

    @field_validator("source")
    @classmethod
    def validate_source_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("source must be an HTTP(S) URL")
        return value


class GeneratedTopics(BaseModel):
    date: date
    news: list[GeneratedNewsItem]

    @model_validator(mode="after")
    def validate_five_distinct_topics(self):
        if len(self.news) != 5:
            raise ValueError("Claude must return exactly five news items")
        normalized_topics = [item.topic.casefold().strip() for item in self.news]
        if len(set(normalized_topics)) != 5:
            raise ValueError("Claude must return five distinct topics")
        return self


def load_profile_and_topics() -> tuple[dict[str, Any], list[str]]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT full_name, headline, "current_role", company, experience_years,
                       skills, location, about, target_role, linkedin_goal,
                       target_audience, topics
                FROM linkedin_profile
                ORDER BY updated_on DESC, created_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    if not row:
        raise ValueError("Create a LinkedIn profile before generating topics.")

    profile = {
        "full_name": row["full_name"],
        "headline": row["headline"],
        "role": row["current_role"],
        "company": row["company"],
        "experience_years": float(row["experience_years"]) if row["experience_years"] is not None else None,
        "skills": row["skills"] or [],
        "location": row["location"],
        "about": row["about"],
        "target_role": row["target_role"],
        "linkedin_goal": row["linkedin_goal"],
        "target_audience": row["target_audience"],
    }
    topics = [topic.strip().strip('"').strip("'").strip() for topic in (row["topics"] or []) if topic.strip()]
    if len(set(topic.casefold() for topic in topics)) < 5:
        raise ValueError("Add at least five distinct content topics to your LinkedIn profile.")
    return profile, topics


def extract_json_response(content: list[dict[str, Any]]) -> dict[str, Any]:
    response_text = "\n".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    ).strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    start = response_text.find("{")
    end = response_text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Claude did not return JSON.")
    return json.loads(response_text[start:end + 1])


def store_current_topics(generated: GeneratedTopics, allowed_topics: list[str]) -> None:
    allowed_by_normalized_name = {topic.casefold(): topic for topic in allowed_topics}
    generated_topic_names = [item.topic.strip() for item in generated.news]
    unknown_topics = [
        topic for topic in generated_topic_names
        if topic.casefold() not in allowed_by_normalized_name
    ]
    if unknown_topics:
        raise ValueError(
            "Claude returned topics outside the saved topic list. "
            f"Generated topics: {generated_topic_names}. "
            f"Outside list: {unknown_topics}. "
            f"Saved topics: {allowed_topics}."
        )

    inserted_items: list[GeneratedNewsItem] = []
    for item in generated.news:
        normalized_topic = item.topic.casefold().strip()
        item.topic = allowed_by_normalized_name[normalized_topic]
        inserted_items.append(item)

    with SessionLocal.begin() as db:
        db.execute(
            text("DELETE FROM current_topics WHERE topic_date = :topic_date"),
            {"topic_date": generated.date},
        )
        for item in inserted_items:
            db.execute(
                text("""
                    INSERT INTO current_topics (
                        topic_id, topic_date, topic, headline, summary,
                        career_relevance, source
                    )
                    VALUES (
                        :topic_id, :topic_date, :topic, :headline, :summary,
                        :career_relevance, :source
                    )
                """),
                {
                    "topic_id": uuid4(),
                    "topic_date": generated.date,
                    "topic": item.topic,
                    "headline": item.headline,
                    "summary": item.summary,
                    "career_relevance": item.career_relevance,
                    "source": item.source,
                },
            )


async def generate_current_topics() -> dict[str, Any]:
    runtime_settings = Settings()
    if not runtime_settings.anthropic_api_key:
        raise ValueError("Save a Claude API key in the dashboard before generating topics.")

    profile, topics = load_profile_and_topics()
    prompt = (
        PROMPT_TEMPLATE
        .replace("{{TOPICS_JSON}}", json.dumps(topics))
        .replace("{{PROFILE_JSON}}", json.dumps(profile))
    )
    request_payload = {
        "model": runtime_settings.claude_model,
        "max_tokens": 2000,
        "messages": [{"role": "user", "content": prompt}],
        "tools": [{
            "type": "web_search_20250305",
            "name": "web_search",
            "max_uses": 5,
        }],
    }

    headers = {
        "x-api-key": runtime_settings.anthropic_api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    if runtime_settings.anthropic_workspace_id:
        headers["anthropic-workspace-id"] = runtime_settings.anthropic_workspace_id

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers=headers,
                json=request_payload,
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
        generated = GeneratedTopics.model_validate(extract_json_response(response.json().get("content", [])))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Claude returned unusable topic data: {exc}") from exc

    store_current_topics(generated, topics)
    return generated.model_dump(mode="json")
