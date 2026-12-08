import logging
from typing import Any, Dict, Optional

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.core.db import SessionLocal

logger = logging.getLogger(__name__)


def get_telegram_config() -> Optional[Dict[str, str]]:
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT bot_token, chat_id, bot_username
                FROM telegram_config
                WHERE is_verified = TRUE
                ORDER BY updated_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    if not row:
        return None
    return dict(row)


async def send_draft_for_review(
    run_id: int,
    topic: Optional[str] = None,
    draft_body: Optional[str] = None,
    base_public_url: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = get_telegram_config()
    if not cfg:
        logger.warning("Cannot send draft to Telegram: bot not configured.")
        return {"success": False, "error": "Telegram bot is not configured."}

    bot_token = cfg["bot_token"]
    chat_id = cfg["chat_id"]

    # Telegram review links use their own public origin. Do not derive this
    # from LINKEDIN_REDIRECT_URI: LinkedIn owns that OAuth callback and it may
    # remain stable while the web-app tunnel changes.
    base_url = (base_public_url or settings.public_base_url or "").rstrip("/")
    if not base_url:
        base_url = "http://localhost:8003"

    feedback_url = f"{base_url}/telegram/feedback?id={run_id}"

    preview_snippet = (draft_body or "Draft prepared.")[:180] + "..." if draft_body and len(draft_body) > 180 else (draft_body or "")

    text_msg = (
        "📝 New LinkedIn Post Ready for Review!\n\n"
        f"Topic: {topic or 'Trending Theme'}\n\n"
        f"{preview_snippet}\n\n"
        "👉 Tap the button below to rate, edit, or post to LinkedIn:"
    )

    payload = {
        "chat_id": chat_id,
        "text": text_msg,
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "📱 Open Review & Feedback Page",
                        "url": feedback_url,
                    }
                ]
            ]
        },
    }

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            resp = await client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json=payload,
            )
            data = resp.json()
            if resp.is_success and data.get("ok"):
                msg_id = data.get("result", {}).get("message_id")
                return {
                    "success": True,
                    "message_id": msg_id,
                    "feedback_url": feedback_url,
                }
            else:
                err = data.get("description", "Failed to send Telegram message.")
                logger.error("Telegram API sendMessage error: %s", err)
                return {"success": False, "error": err}
        except Exception as exc:
            logger.exception("Failed to dispatch draft to Telegram")
            return {"success": False, "error": str(exc)}
