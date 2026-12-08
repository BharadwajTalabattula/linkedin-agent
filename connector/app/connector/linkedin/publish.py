"""LinkedIn publishing for approved pipeline drafts.

The connector owns the LinkedIn access token and is the only app that talks to
LinkedIn.  A publish is looked up by the controller monitor id, so the review
page never has to receive an access token.
"""

import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.core.db import SessionLocal

logger = logging.getLogger(__name__)
router = APIRouter(tags=["linkedin"])

LINKEDIN_POSTS_URL = "https://api.linkedin.com/rest/posts"
LINKEDIN_IMAGES_URL = "https://api.linkedin.com/rest/images"
LINKEDIN_VERSION = os.getenv("LINKEDIN_API_VERSION", "202601")


class PublishError(RuntimeError):
    """An expected LinkedIn publishing failure."""


class PublishRequest(BaseModel):
    run_id: Optional[int] = Field(default=None, ge=1)
    post_id: Optional[UUID] = None
    include_image: bool = True


def _headers(access_token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }


def _load_publish_context(
    run_id: Optional[int], post_id: Optional[UUID]
) -> Dict[str, Any]:
    if not run_id and not post_id:
        raise PublishError("run_id or post_id is required.")

    with SessionLocal() as db:
        if run_id:
            row = db.execute(
                text("""
                    SELECT pm.id AS run_id, pm.topic, pm.draft_post,
                           pm.created_on, s.post_id, s.state
                    FROM pipeline_monitor pm
                    LEFT JOIN post_pipeline_state s ON s.monitor_id = pm.id
                    WHERE pm.id = :run_id
                """),
                {"run_id": run_id},
            ).mappings().first()
        else:
            row = db.execute(
                text("""
                    SELECT pm.id AS run_id, pm.topic, pm.draft_post,
                           pm.created_on, s.post_id, s.state
                    FROM post_pipeline_state s
                    JOIN pipeline_monitor pm ON pm.id = s.monitor_id
                    WHERE s.post_id = :post_id
                """),
                {"post_id": post_id},
            ).mappings().first()

        token = db.execute(
            text("""
                SELECT member_sub, access_token, token_type, expires_at
                FROM linkedin_tokens
                WHERE expires_at > NOW()
                ORDER BY updated_on DESC
                LIMIT 1
            """)
        ).mappings().first()

    if not row:
        raise PublishError("The approved pipeline run was not found.")
    if not token:
        raise PublishError("LinkedIn is not authenticated or its token has expired.")
    if row.get("state") and row["state"] != "approved":
        raise PublishError(f"The post cannot be published from state {row['state']}.")

    raw_body = row.get("draft_post")
    if isinstance(raw_body, dict):
        raw_body = raw_body.get("full_post") or ""
    body = str(raw_body or "").strip()
    if not body:
        raise PublishError("The approved draft has no post text.")

    result = dict(row)
    result["body"] = body
    result["token"] = dict(token)
    return result


def _load_image_path(topic: Optional[str], created_on: Any) -> Optional[Path]:
    """Return the generated image associated with this run, if available."""
    with SessionLocal() as db:
        row = db.execute(
            text("""
                SELECT li.file_path
                FROM linkedin_images li
                LEFT JOIN current_topics ct ON ct.topic_id = li.topic_id
                WHERE (
                    :topic <> '' AND ct.topic = :topic
                ) OR li.created_at >= :created_on
                ORDER BY CASE WHEN ct.topic = :topic THEN 0 ELSE 1 END,
                         li.created_at DESC
                LIMIT 1
            """),
            {"topic": topic or "", "created_on": created_on},
        ).mappings().first()
    if not row or not row.get("file_path"):
        return None
    path = Path(row["file_path"])
    return path if path.is_file() else None


async def _upload_image(
    client: httpx.AsyncClient,
    access_token: str,
    owner: str,
    image_path: Path,
) -> str:
    response = await client.post(
        f"{LINKEDIN_IMAGES_URL}?action=initializeUpload",
        headers=_headers(access_token),
        json={"initializeUploadRequest": {"owner": owner}},
    )
    if response.status_code >= 300:
        raise PublishError(f"LinkedIn image registration failed ({response.status_code}).")
    try:
        value = response.json()["value"]
        upload_url = value["uploadUrl"]
        image_urn = value["image"]
    except (ValueError, KeyError, TypeError) as exc:
        raise PublishError("LinkedIn returned an invalid image upload response.") from exc

    upload_response = await client.put(
        upload_url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "image/jpeg" if image_path.suffix.lower() in {".jpg", ".jpeg"} else "image/png",
        },
        content=image_path.read_bytes(),
    )
    if upload_response.status_code >= 300:
        raise PublishError(f"LinkedIn image upload failed ({upload_response.status_code}).")
    return image_urn


async def publish_linkedin_post(
    *,
    run_id: Optional[int] = None,
    post_id: Optional[UUID] = None,
    include_image: bool = True,
) -> Dict[str, Any]:
    """Publish the approved draft and return LinkedIn's post identifier."""
    context = _load_publish_context(run_id, post_id)
    token = context["token"]
    access_token = token["access_token"]
    author = f"urn:li:person:{token['member_sub']}"

    image_urn = None
    image_path = _load_image_path(context.get("topic"), context.get("created_on")) if include_image else None
    async with httpx.AsyncClient(timeout=45) as client:
        if image_path:
            image_urn = await _upload_image(client, access_token, author, image_path)

        payload: Dict[str, Any] = {
            "author": author,
            "commentary": context["body"],
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        if image_urn:
            payload["content"] = {
                "media": {
                    "title": context.get("topic") or "LinkedIn post image",
                    "id": image_urn,
                }
            }

        try:
            response = await client.post(
                LINKEDIN_POSTS_URL,
                headers=_headers(access_token),
                json=payload,
            )
        except httpx.HTTPError as exc:
            logger.exception("LinkedIn publish request failed")
            raise PublishError("Could not reach LinkedIn.") from exc

    if response.status_code >= 300:
        try:
            detail = response.json().get("message") or response.json().get("serviceErrorCode")
        except ValueError:
            detail = None
        raise PublishError(
            f"LinkedIn rejected the post ({response.status_code})"
            + (f": {detail}" if detail else ".")
        )

    linkedin_post_id = response.headers.get("x-restli-id") or response.headers.get("x-restli-id".lower())
    return {
        "success": True,
        "run_id": context.get("run_id"),
        "post_id": str(context["post_id"]) if context.get("post_id") else None,
        "linkedin_post_id": linkedin_post_id,
        "image_attached": bool(image_urn),
    }


@router.post("/linkedin/publish")
async def publish_endpoint(request: PublishRequest) -> Dict[str, Any]:
    try:
        return await publish_linkedin_post(
            run_id=request.run_id,
            post_id=request.post_id,
            include_image=request.include_image,
        )
    except PublishError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
