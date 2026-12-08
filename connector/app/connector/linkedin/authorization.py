
import hashlib
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import text

from app.core.config import settings
from app.core.db import SessionLocal

router = APIRouter()
STATE_TTL_MINUTES = 10


def hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


@router.get("/auth/linkedin")
def linkedin_authorize():
    if not all([
        settings.linkedin_client_id,
        settings.linkedin_client_secret,
        settings.linkedin_redirect_uri,
    ]):
        raise HTTPException(
            status_code=503,
            detail="LinkedIn OAuth configuration is incomplete.",
        )

    state = secrets.token_urlsafe(32)

    with SessionLocal.begin() as db:
        db.execute(
            text("""
                INSERT INTO oauth_states
                    (state, expires_on)
                VALUES (
                    :state,
                    NOW() + (:ttl * INTERVAL '1 minute')
                )
            """),
            {
                "state": hash_state(state),
                "ttl": STATE_TTL_MINUTES,
            },
        )

    params = {
        "response_type": "code",
        "client_id": settings.linkedin_client_id,
        "redirect_uri": settings.linkedin_redirect_uri,
        "state": state,
        "scope": "openid profile w_member_social",
    }

    url = (
        "https://www.linkedin.com/oauth/v2/authorization?"
        + urlencode(params)
    )

    return RedirectResponse(url=url, status_code=302)
