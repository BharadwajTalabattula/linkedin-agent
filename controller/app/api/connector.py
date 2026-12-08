import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import settings
from app.core.db import SessionLocal

router = APIRouter(prefix="/connector", tags=["connector"])
logger = logging.getLogger(__name__)

CONNECTOR_ENV_PATH = Path(__file__).resolve().parent.parent.parent.parent / "connector" / ".env"


class LinkedInConfig(BaseModel):
    client_id: str
    client_secret: str
    redirect_uri: Optional[str] = None


@router.get("/health")
async def check_connector_health():
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            resp = await client.get(f"{settings.connector_url}/health")
            if resp.status_code == 200:
                return {"status": "ok", "url": settings.connector_url}
    except Exception as exc:
        logger.warning("Connector health check failed: %s", exc)
    return {"status": "unreachable", "url": settings.connector_url}


@router.get("/linkedin/status")
def get_linkedin_status():
    with SessionLocal() as db:
        token_row = db.execute(
            text("""
                SELECT member_sub, member_name, token_type, expires_at, created_on, updated_on
                FROM linkedin_tokens
                ORDER BY updated_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    # Read current redirect_uri from connector .env if available
    redirect_uri = ""
    client_id = ""
    if CONNECTOR_ENV_PATH.exists():
        for line in CONNECTOR_ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("LINKEDIN_REDIRECT_URI="):
                redirect_uri = line.split("=", 1)[1].strip()
            elif line.startswith("LINKEDIN_CLIENT_ID="):
                client_id = line.split("=", 1)[1].strip()

    if not token_row:
        return {
            "is_authenticated": False,
            "member_name": None,
            "member_sub": None,
            "expires_at": None,
            "days_remaining": 0,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "auth_url": f"{settings.connector_url}/auth/linkedin",
        }

    now = datetime.now(timezone.utc)
    expires_at = token_row["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    is_valid = expires_at > now
    days_remaining = max(0, int((expires_at - now).total_seconds() / 86400))

    return {
        "is_authenticated": is_valid,
        "member_name": token_row["member_name"],
        "member_sub": token_row["member_sub"],
        "expires_at": expires_at.isoformat(),
        "days_remaining": days_remaining,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "auth_url": f"{settings.connector_url}/auth/linkedin",
    }


@router.post("/linkedin/config")
def save_linkedin_config(config: LinkedInConfig):
    if not config.client_id or not config.client_secret:
        raise HTTPException(status_code=400, detail="Client ID and Client Secret are required.")

    # Read existing connector .env lines
    existing_lines = []
    if CONNECTOR_ENV_PATH.exists():
        existing_lines = CONNECTOR_ENV_PATH.read_text(encoding="utf-8").splitlines()

    new_lines = []
    has_client_id = False
    has_client_secret = False
    has_redirect = False
    current_redirect = ""

    for line in existing_lines:
        trimmed = line.strip()
        if trimmed.startswith("LINKEDIN_CLIENT_ID="):
            new_lines.append(f"LINKEDIN_CLIENT_ID={config.client_id.strip()}")
            has_client_id = True
        elif trimmed.startswith("LINKEDIN_CLIENT_SECRET="):
            new_lines.append(f"LINKEDIN_CLIENT_SECRET={config.client_secret.strip()}")
            has_client_secret = True
        elif trimmed.startswith("LINKEDIN_REDIRECT_URI="):
            if config.redirect_uri:
                new_lines.append(f"LINKEDIN_REDIRECT_URI={config.redirect_uri.strip()}")
                current_redirect = config.redirect_uri.strip()
            else:
                new_lines.append(line)
                current_redirect = trimmed.split("=", 1)[1].strip()
            has_redirect = True
        else:
            new_lines.append(line)

    if not has_client_id:
        new_lines.append(f"LINKEDIN_CLIENT_ID={config.client_id.strip()}")
    if not has_client_secret:
        new_lines.append(f"LINKEDIN_CLIENT_SECRET={config.client_secret.strip()}")
    if not has_redirect and config.redirect_uri:
        new_lines.append(f"LINKEDIN_REDIRECT_URI={config.redirect_uri.strip()}")
        current_redirect = config.redirect_uri.strip()

    CONNECTOR_ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    return {
        "status": "saved",
        "redirect_uri": current_redirect,
        "message": "Credentials updated successfully.",
    }


class TelegramAuthPayload(BaseModel):
    bot_token: str
    chat_id: str


@router.get("/telegram/status")
async def get_telegram_status_proxy():
    try:
        async with httpx.AsyncClient(timeout=4) as client:
            resp = await client.get(f"{settings.connector_url}/telegram/status")
            return resp.json()
    except Exception as exc:
        return {"is_configured": False, "error": str(exc)}


@router.post("/telegram/authorize")
async def authorize_telegram_proxy(payload: TelegramAuthPayload):
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(f"{settings.connector_url}/telegram/authorize", json=payload.model_dump())
            if not resp.is_success:
                data = resp.json()
                raise HTTPException(status_code=resp.status_code, detail=data.get("detail", "Telegram authorization failed."))
            return resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Connector service (Port 8003): {exc}")

