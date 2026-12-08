import json
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


RESEARCH_PROMPT = """You are a research verifier. Input is one row from the current_topics table:

topic_date: {{topic_date}}
topic: {{topic}}
headline: {{headline}}
source: {{source}}

Steps:
1. Fetch the source URL. If it fails or doesn't match the headline, search the web for the headline.
2. Confirm the headline with at least one other independent, reputable source.
3. Check that the facts (names, numbers, dates) match the topic_date.
4. Pick exactly TWO keywords that capture the core of the verified story.
   - Each keyword: 1-3 words, specific (e.g. "Gemini 4", "API pricing"), not generic (avoid "AI", "news", "tech").

Rules:
- Use only what you retrieved. Never fill gaps from memory.
- If the headline can't be verified, return "UNVERIFIED".
- Don't quote articles; paraphrase.

Output ONLY this JSON, nothing else:
{"research_keywords": "keyword1, keyword2", "status": "VERIFIED | UNVERIFIED"}
"""


class ResearchResult(BaseModel):
    research_keywords: str = ""
    status: str

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: str) -> str:
        normalized = str(value).strip().upper()
        if normalized not in {"VERIFIED", "UNVERIFIED"}:
            raise ValueError("status must be VERIFIED or UNVERIFIED")
        return normalized

    @model_validator(mode="after")
    def validate_keywords(self):
        if self.status == "UNVERIFIED":
            self.research_keywords = ""
            return self

        keywords = [keyword.strip() for keyword in self.research_keywords.split(",") if keyword.strip()]
        if len(keywords) != 2:
            raise ValueError("VERIFIED results must contain exactly two comma-separated keywords")
        if any(not 1 <= len(keyword.split()) <= 3 for keyword in keywords):
            raise ValueError("Each research keyword must contain one to three words")
        self.research_keywords = ", ".join(keywords)
        return self


def extract_json_response(content: list[dict[str, Any]]) -> dict[str, Any]:
    response_text = "\n".join(
        block.get("text", "") for block in content if block.get("type") == "text"
    ).strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    start = response_text.find("{")
    end = response_text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Claude did not return research JSON.")
    return json.loads(response_text[start:end + 1])


def load_current_topics() -> list[dict[str, Any]]:
    today = date.today()
    with SessionLocal() as db:
        query = text("""
            SELECT topic_id, topic_date, topic, headline, source
            FROM current_topics
            WHERE topic_date = :today
            ORDER BY created_on
        """)
        rows = db.execute(query, {"today": today}).mappings().all()
    return [dict(row) for row in rows]


async def verify_topic(row: dict[str, Any], runtime_settings: Settings) -> ResearchResult:
    prompt = RESEARCH_PROMPT.replace("{{topic_date}}", row["topic_date"].isoformat())
    prompt = prompt.replace("{{topic}}", row["topic"])
    prompt = prompt.replace("{{headline}}", row["headline"])
    prompt = prompt.replace("{{source}}", row["source"])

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
        "tools": [{
            "type": "web_search_20250305",
            "name": "web_search",
            "max_uses": 5,
        }],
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
        return ResearchResult.model_validate(extract_json_response(response.json().get("content", [])))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Claude returned invalid research data: {exc}") from exc


async def research_current_topics() -> dict[str, Any]:
    runtime_settings = Settings()
    if not runtime_settings.anthropic_api_key:
        raise ValueError("Save a Claude API key before running research verification.")

    rows = load_current_topics()
    if not rows:
        raise ValueError("No current_topics rows are available to verify.")

    results = []
    for row in rows:
        error = None
        try:
            verified = await verify_topic(row, runtime_settings)
        except Exception as exc:
            verified = ResearchResult(status="UNVERIFIED")
            error = str(exc)

        with SessionLocal.begin() as db:
            db.execute(
                text("""
                    UPDATE current_topics
                    SET research_keywords = :research_keywords,
                        research_status = :research_status,
                        updated_on = NOW()
                    WHERE topic_id = :topic_id
                """),
                {
                    "topic_id": row["topic_id"],
                    "research_keywords": verified.research_keywords,
                    "research_status": verified.status,
                },
            )

        results.append({
            "topic_id": str(row["topic_id"]),
            "topic": row["topic"],
            "status": verified.status,
            "research_keywords": verified.research_keywords,
            "error": error,
        })

    return {
        "topic_date": rows[0]["topic_date"].isoformat(),
        "count": len(results),
        "results": results,
    }
