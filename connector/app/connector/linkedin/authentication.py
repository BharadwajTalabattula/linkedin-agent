import hashlib
import logging
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from app.core.config import settings
from app.core.db import SessionLocal

router = APIRouter()
logger = logging.getLogger(__name__)


def hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


@router.get("/auth/linkedin/callback")
async def linkedin_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
):
    if error:
        raise HTTPException(
            status_code=400,
            detail="LinkedIn authorization was declined or failed.",
        )

    if not code or not state:
        raise HTTPException(
            status_code=400,
            detail="Missing OAuth code or state.",
        )

    # Validate and consume the OAuth state exactly once.
    with SessionLocal.begin() as db:
        consumed = db.execute(
            text("""
                UPDATE oauth_states
                SET used_on = NOW(),
                    updated_on = NOW()
                WHERE state = :state
                  AND used_on IS NULL
                  AND expires_on > NOW()
                RETURNING state
            """),
            {"state": hash_state(state)},
        ).first()

    if not consumed:
        raise HTTPException(
            status_code=400,
            detail="Invalid, expired, or already-used OAuth state.",
        )

    token_url = "https://www.linkedin.com/oauth/v2/accessToken"

    token_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.linkedin_redirect_uri,
        "client_id": settings.linkedin_client_id,
        "client_secret": settings.linkedin_client_secret,
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                token_url,
                data=token_data,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded"
                },
            )

            if response.status_code != 200:
                logger.error(
                    "LinkedIn token exchange failed: HTTP %s",
                    response.status_code,
                )
                raise HTTPException(
                    status_code=502,
                    detail="LinkedIn token exchange failed.",
                )

            token_result = response.json()
            access_token = token_result.get("access_token")
            expires_in = token_result.get("expires_in")

            if not access_token or not expires_in:
                raise HTTPException(
                    status_code=502,
                    detail="Incomplete token response from LinkedIn.",
                )

            profile_response = await client.get(
                "https://api.linkedin.com/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )

            if profile_response.status_code != 200:
                logger.error(
                    "LinkedIn identity verification failed: HTTP %s",
                    profile_response.status_code,
                )
                raise HTTPException(
                    status_code=502,
                    detail="Could not verify LinkedIn member identity.",
                )

            profile = profile_response.json()

    except httpx.RequestError as exc:
        logger.exception("LinkedIn network request failed")
        raise HTTPException(
            status_code=502,
            detail="Could not contact LinkedIn.",
        ) from exc

    member_sub = profile.get("sub")
    if not member_sub:
        raise HTTPException(
            status_code=502,
            detail="Could not retrieve LinkedIn member identity (sub).",
        )

    token_type = token_result.get("token_type", "Bearer")

    try:
        with SessionLocal.begin() as db:
            db.execute(
                text("""
                    INSERT INTO linkedin_tokens (
                        member_sub,
                        access_token,
                        token_type,
                        expires_at,
                        member_name,
                        updated_on
                    )
                    VALUES (
                        :member_sub,
                        :access_token,
                        :token_type,
                        NOW() + (:expires_in * INTERVAL '1 second'),
                        :member_name,
                        NOW()
                    )
                    ON CONFLICT (member_sub) DO UPDATE
                    SET access_token = EXCLUDED.access_token,
                        token_type = EXCLUDED.token_type,
                        expires_at = EXCLUDED.expires_at,
                        member_name = EXCLUDED.member_name,
                        updated_on = NOW()
                """),
                {
                    "member_sub": member_sub,
                    "access_token": access_token,
                    "token_type": token_type,
                    "expires_in": int(expires_in),
                    "member_name": profile.get("name"),
                },
            )
    except Exception as exc:
        logger.exception("LinkedIn token database storage failed")
        raise HTTPException(
            status_code=500,
            detail="Authentication succeeded, but token storage in database failed.",
        ) from exc

    return {
        "message": "LinkedIn authentication successful.",
        "member_name": profile.get("name"),
        "member_sub": profile.get("sub"),
        "expires_in_seconds": int(expires_in),
        "publishing_enabled": True,
    }
