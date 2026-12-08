import base64
import argparse
import asyncio
import json
import random
import re
from datetime import date
from pathlib import Path
from typing import Any, Optional, Union
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal
from app.core.provider_config import gemini_config


EXTRACTOR_PROMPT = """Description: {{DESCRIPTION}}

Extract and output in this exact format:

BRANDS: company/product names mentioned (max 3)

LOGOS: the official logo/symbol of each brand (e.g. Gemini four-point sparkle gradient, Claude coral starburst)

COLORS: each brand's official colors (hex if known)

HERO TEXT: the main product/event name (max 4 words)

KEY FACTS: 2-3 short facts or numbers from the description (max 3 words each, e.g. "$2 input", "50% off", "6.5M lines")

LAYOUT: choose one: single centered hero | hero with 2 side cards | comparison cards | pricing card
"""


IMAGE_PROMPT = """Create a clean, modern 16:9 tech-announcement graphic.

VISIBLE TEXT (only these, spelled exactly):

- Title: {HERO_TEXT}
- Badges: {KEY_FACTS}
- Brand names next to their logos: {BRANDS}

VISUAL INSTRUCTIONS (never write these as text):

- Logos: {LOGOS}
- Colors: use {COLORS} only as the palette for shapes and background; never print color codes.
- Layout: {LAYOUT}. Do not use the layout shown in any earlier image.
- Style: premium product-launch look, lots of white space, aligned elements, soft shadows.
- Make the title the largest element, badges smaller, logos medium.

DO NOT: print hex codes, curly braces, brackets, labels like "layout" or "colors", extra words, people, photos, or watermarks.
"""


RANDOM_LAYOUTS = [
    "big centered title with logos left and right",
    "split screen, one brand per half, title across the middle",
    "vertical stack: logos on top, title center, badges in a row at bottom",
    "dark gradient background, white title, badges as pills below",
    "large logo center, title below, badges around it in a circle",
]

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
IMAGE_OUTPUT_DIR = REPOSITORY_ROOT / "generated_images"


def _response_text(response_json: dict[str, Any]) -> str:
    chunks: list[str] = []
    for candidate in response_json.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            if part.get("text"):
                chunks.append(part["text"])
    return "\n".join(chunks).strip()


def _extractor_fields(response_text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in response_text.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip().upper() in {
            "BRANDS", "LOGOS", "COLORS", "HERO TEXT", "KEY FACTS", "LAYOUT"
        }:
            fields[key.strip().upper()] = value.strip()

    required = {"BRANDS", "LOGOS", "COLORS", "HERO TEXT", "KEY FACTS", "LAYOUT"}
    missing = sorted(required - fields.keys())
    if missing:
        raise RuntimeError(f"Gemini extractor omitted fields: {', '.join(missing)}")
    return fields


def _safe_filename(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return (slug or "linkedin-topic")[:70]


def load_current_topic(topic_id: Optional[Union[UUID, str]] = None) -> tuple[dict[str, Any], UUID]:
    today = date.today()
    with SessionLocal() as db:
        if topic_id:
            query = text("""
                SELECT topic_id, topic, headline, summary, career_relevance, research_keywords
                FROM current_topics
                WHERE topic_id = CAST(:topic_id AS uuid)
                  AND topic_date = :today
                LIMIT 1
            """)
            row = db.execute(query, {"topic_id": str(topic_id), "today": today}).mappings().first()
        else:
            query = text("""
                SELECT topic_id, topic, headline, summary, career_relevance, research_keywords
                FROM current_topics
                WHERE topic_date = :today
                ORDER BY post_rank NULLS LAST, created_on DESC
                LIMIT 1
            """)
            row = db.execute(query, {"today": today}).mappings().first()

    if not row:
        raise ValueError("No current topic is available for image generation.")
    topic = dict(row)
    return topic, topic["topic_id"]


def topic_description(topic: dict[str, Any]) -> dict[str, Any]:
    return {
        "topic": topic["topic"],
        "headline": topic["headline"],
        "summary": topic["summary"],
        "career_relevance": topic["career_relevance"],
        "research_keywords": topic.get("research_keywords") or "",
    }


async def _gemini_request(
    api_key: str,
    model: str,
    payload: dict[str, Any],
    timeout: float = 180,
) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                url,
                headers={"x-goog-api-key": api_key, "content-type": "application/json"},
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise RuntimeError("Could not reach the Gemini API.") from exc

    if not response.is_success:
        try:
            detail = response.json().get("error", {}).get("message", "Gemini API request failed.")
        except ValueError:
            detail = "Gemini API request failed."
        raise RuntimeError(detail)
    return response.json()


async def extract_visual_brief(description: Any, runtime_settings: Settings) -> dict[str, str]:
    prompt = EXTRACTOR_PROMPT.replace(
        "{{DESCRIPTION}}", json.dumps(description, ensure_ascii=False)
    )
    response = await _gemini_request(
        runtime_settings.gemini_api_key,
        runtime_settings.gemini_text_model,
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["TEXT"]},
        },
    )
    response_text = _response_text(response)
    if not response_text:
        raise RuntimeError("Gemini extractor returned no text.")
    return _extractor_fields(response_text)


async def generate_image(
    description: Optional[Any] = None,
    topic_id: Optional[Union[UUID, str]] = None,
    image_status: str = "GENERATED",
) -> dict[str, Any]:
    """Generate and save one image. With no description, use today's current topic."""
    runtime_settings = Settings()
    gemini = gemini_config(runtime_settings)
    if not gemini["api_key"]:
        raise ValueError("Save a Gemini API key before generating an image.")

    resolved_topic_id: Optional[UUID] = UUID(str(topic_id)) if topic_id else None
    topic = None
    if description is None:
        topic, resolved_topic_id = load_current_topic(topic_id)
        description = topic_description(topic)
    elif topic_id:
        resolved_topic_id = UUID(str(topic_id))

    runtime_settings.gemini_api_key = gemini["api_key"]
    runtime_settings.gemini_text_model = gemini["text_model"]
    runtime_settings.gemini_image_model = gemini["image_model"]
    extracted = await extract_visual_brief(description, runtime_settings)
    layout = random.choice(RANDOM_LAYOUTS)
    image_prompt = IMAGE_PROMPT.format(
        HERO_TEXT=extracted["HERO TEXT"],
        KEY_FACTS=extracted["KEY FACTS"],
        BRANDS=extracted["BRANDS"],
        LOGOS=extracted["LOGOS"],
        COLORS=extracted["COLORS"],
        LAYOUT=layout,
    )
    response = await _gemini_request(
        runtime_settings.gemini_api_key,
        runtime_settings.gemini_image_model,
        {
            "contents": [{"parts": [{"text": image_prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {"aspectRatio": "16:9", "imageSize": "2K"},
            },
        },
    )

    image_data = None
    mime_type = "image/png"
    for candidate in response.get("candidates", []):
        for part in candidate.get("content", {}).get("parts", []):
            inline_data = part.get("inlineData") or part.get("inline_data")
            if inline_data and inline_data.get("data"):
                image_data = inline_data["data"]
                mime_type = inline_data.get("mimeType", mime_type)
                break
        if image_data:
            break
    if not image_data:
        raise RuntimeError("Gemini returned no image data.")

    extension = ".jpg" if "jpeg" in mime_type.lower() else ".png"
    image_id = uuid4()
    image_name = f"{_safe_filename(extracted['HERO TEXT'])}-{image_id.hex[:12]}{extension}"
    IMAGE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    image_path = IMAGE_OUTPUT_DIR / image_name
    image_path.write_bytes(base64.b64decode(image_data))

    status = image_status.strip().upper() or "GENERATED"
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO linkedin_images
                    (id, image_name, file_path, topic_id, image_status)
                VALUES
                    (:id, :image_name, :file_path, :topic_id, :image_status)
            """),
            {
                "id": image_id,
                "image_name": image_name,
                "file_path": str(image_path),
                "topic_id": resolved_topic_id,
                "image_status": status,
            },
        )

    return {
        "id": str(image_id),
        "image_name": image_name,
        "file_path": str(image_path),
        "topic_id": str(resolved_topic_id) if resolved_topic_id else None,
        "image_status": status,
        "model": runtime_settings.gemini_image_model,
        "layout": layout,
        "extractor": extracted,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate and store a LinkedIn tech graphic with Gemini.")
    parser.add_argument(
        "--description",
        help="Manual topic description. If omitted, today's current_topics row is used.",
    )
    parser.add_argument("--topic-id", help="Optional current_topics.topic_id UUID.")
    args = parser.parse_args()
    result = asyncio.run(generate_image(description=args.description, topic_id=args.topic_id))
    print(json.dumps(result, indent=2, ensure_ascii=False))
