from typing import Any

from sqlalchemy import text

from app.core.config import Settings
from app.core.db import SessionLocal


def gemini_config(runtime_settings: Settings) -> dict[str, Any]:
    """Read Gemini settings from environment first, then shared DB config."""
    config = {
        "api_key": runtime_settings.gemini_api_key,
        "image_model": runtime_settings.gemini_image_model,
        "text_model": runtime_settings.gemini_text_model,
    }
    if config["api_key"]:
        return config

    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT api_key, settings
                FROM llm_provider_credentials
                WHERE provider = 'gemini'
            """)
        ).mappings().first()
    if not row:
        return config

    saved_settings = row["settings"] or {}
    return {
        "api_key": row["api_key"],
        "image_model": saved_settings.get("image_model") or config["image_model"],
        "text_model": saved_settings.get("text_model") or config["text_model"],
    }
