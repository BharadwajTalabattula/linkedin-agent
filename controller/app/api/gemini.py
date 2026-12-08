import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.core.db import SessionLocal


router = APIRouter(prefix="/gemini", tags=["gemini"])


class GeminiConfigPayload(BaseModel):
    api_key: str = ""
    image_model: str = "gemini-3-pro-image"
    text_model: str = "gemini-3.6-flash"


def _saved_gemini() -> dict[str, Any]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT api_key, settings
                FROM llm_provider_credentials
                WHERE provider = 'gemini'
            """)
        ).mappings().first()
    if not row:
        return {"api_key": "", "settings": {}}
    return {"api_key": row["api_key"], "settings": row["settings"] or {}}


@router.get("/status")
def get_gemini_status():
    saved = _saved_gemini()
    api_key = saved["api_key"]
    config = saved["settings"]
    return {
        "is_configured": bool(api_key),
        "masked_key": f"{api_key[:7]}...{api_key[-4:]}" if len(api_key) > 11 else None,
        "image_model": config.get("image_model", "gemini-3-pro-image"),
        "text_model": config.get("text_model", "gemini-3.6-flash"),
    }


@router.post("/config")
def save_gemini_config(payload: GeminiConfigPayload):
    saved = _saved_gemini()
    api_key = payload.api_key.strip() or saved["api_key"]
    if not api_key:
        raise HTTPException(status_code=400, detail="Gemini API key is required.")

    image_model = payload.image_model.strip() or "gemini-3-pro-image"
    text_model = payload.text_model.strip() or "gemini-3.6-flash"
    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO llm_provider_credentials (provider, api_key, settings, updated_at)
                VALUES ('gemini', :api_key, CAST(:settings AS jsonb), NOW())
                ON CONFLICT (provider) DO UPDATE SET
                    api_key = EXCLUDED.api_key,
                    settings = EXCLUDED.settings,
                    updated_at = NOW()
            """),
            {
                "api_key": api_key,
                "settings": json.dumps({
                    "image_model": image_model,
                    "text_model": text_model,
                }),
            },
        )
    return {"status": "saved", "message": "Gemini API configuration saved."}
