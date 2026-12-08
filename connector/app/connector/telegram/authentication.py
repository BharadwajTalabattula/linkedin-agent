import logging
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from app.core.db import SessionLocal

router = APIRouter(prefix="/telegram", tags=["telegram"])
logger = logging.getLogger(__name__)

ENV_PATH = Path(__file__).resolve().parent.parent.parent.parent / ".env"


class TelegramAuthRequest(BaseModel):
    bot_token: str
    chat_id: str


@router.get("/status")
def get_telegram_status():
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT bot_token, chat_id, bot_username, is_verified, updated_on
                FROM telegram_config
                ORDER BY updated_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    if not row:
        return {
            "is_configured": False,
            "bot_username": None,
            "chat_id": None,
        }

    token = row["bot_token"]
    masked_token = f"{token[:6]}...{token[-4:]}" if len(token) > 10 else "***"

    return {
        "is_configured": bool(row["is_verified"]),
        "bot_username": row["bot_username"],
        "chat_id": row["chat_id"],
        "masked_token": masked_token,
        "updated_on": row["updated_on"].isoformat() if row["updated_on"] else None,
    }


@router.post("/authorize")
async def authenticate_telegram(payload: TelegramAuthRequest):
    bot_token = payload.bot_token.strip()
    chat_id = payload.chat_id.strip()

    if not bot_token or not chat_id:
        raise HTTPException(
            status_code=400,
            detail="Both Telegram Bot Token and Chat ID are required.",
        )

    async with httpx.AsyncClient(timeout=10) as client:
        try:
            me_resp = await client.get(f"https://api.telegram.org/bot{bot_token}/getMe")
            me_data = me_resp.json()

            if not me_resp.is_success or not me_data.get("ok"):
                error_desc = me_data.get("description", "Invalid bot token.")
                raise HTTPException(
                    status_code=400,
                    detail=f"Telegram token validation failed: {error_desc}",
                )

            bot_info = me_data.get("result", {})
            bot_username = bot_info.get("username", "UnknownBot")
            bot_name = bot_info.get("first_name", "Bot")

        except httpx.RequestError as exc:
            logger.exception("Failed to connect to Telegram getMe")
            raise HTTPException(
                status_code=502,
                detail=f"Could not reach Telegram API: {exc}",
            ) from exc

        try:
            welcome_text = (
                "LinkedIn Bot Connected!\n\n"
                f"Hello! I am {bot_name} (@{bot_username}).\n"
                "Your Telegram connection is verified. You will receive LinkedIn post drafts here for one-click review and approval."
            )
            msg_resp = await client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": welcome_text,
                },
            )
            msg_data = msg_resp.json()

            if not msg_resp.is_success or not msg_data.get("ok"):
                error_desc = msg_data.get("description", "Failed to send verification message.")
                raise HTTPException(
                    status_code=400,
                    detail=f"Could not send message to Chat ID '{chat_id}': {error_desc}. Ensure you clicked /start on your bot first.",
                )

        except httpx.RequestError as exc:
            logger.exception("Failed to send Telegram test message")
            raise HTTPException(
                status_code=502,
                detail=f"Could not send Telegram test message: {exc}",
            ) from exc

    try:
        with SessionLocal.begin() as db:
            db.execute(
                text("""
                    INSERT INTO telegram_config (bot_token, chat_id, bot_username, is_verified, updated_on)
                    VALUES (:token, :chat, :username, TRUE, NOW())
                """),
                {
                    "token": bot_token,
                    "chat": chat_id,
                    "username": bot_username,
                },
            )
    except Exception as exc:
        logger.exception("Failed to persist Telegram config to database")
        raise HTTPException(
            status_code=500,
            detail="Verified Telegram bot, but failed to save to database.",
        ) from exc

    if ENV_PATH.exists():
        try:
            lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
            new_lines = []
            has_token = False
            has_chat = False
            for line in lines:
                trimmed = line.strip()
                if trimmed.startswith("TELEGRAM_BOT_TOKEN="):
                    new_lines.append(f"TELEGRAM_BOT_TOKEN={bot_token}")
                    has_token = True
                elif trimmed.startswith("TELEGRAM_CHAT_ID="):
                    new_lines.append(f"TELEGRAM_CHAT_ID={chat_id}")
                    has_chat = True
                else:
                    new_lines.append(line)
            if not has_token:
                new_lines.append(f"TELEGRAM_BOT_TOKEN={bot_token}")
            if not has_chat:
                new_lines.append(f"TELEGRAM_CHAT_ID={chat_id}")
            ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    return {
        "success": True,
        "bot_username": bot_username,
        "bot_name": bot_name,
        "chat_id": chat_id,
        "message": f"Successfully connected to @{bot_username} and sent confirmation ping!",
    }
