from typing import Any, Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.core.config import settings


router = APIRouter(prefix="/images", tags=["images"])


class ImageGeneratePayload(BaseModel):
    description: Optional[Any] = None
    topic_id: Optional[UUID] = None
    image_status: str = "GENERATED"


@router.post("/generate")
async def generate_image(payload: ImageGeneratePayload):
    try:
        async with httpx.AsyncClient(timeout=360) as client:
            response = await client.post(
                f"{settings.llm_url}/images/generate",
                json=payload.model_dump(exclude_none=True),
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach the LLM image service.") from exc

    try:
        data = response.json()
    except ValueError:
        data = {"detail": "The LLM image service returned an invalid response."}
    if not response.is_success:
        raise HTTPException(
            status_code=response.status_code,
            detail=data.get("detail", "Image generation failed."),
        )

    if data.get("id"):
        data["image_url"] = f"/api/images/{data['id']}/file"
    return data


@router.get("/{image_id}/file")
async def download_image(image_id: UUID):
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.get(f"{settings.llm_url}/images/{image_id}/file")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach the LLM image service.") from exc

    if not response.is_success:
        try:
            detail = response.json().get("detail", "Image was not found.")
        except ValueError:
            detail = "Image was not found."
        raise HTTPException(status_code=response.status_code, detail=detail)
    return Response(
        content=response.content,
        media_type=response.headers.get("content-type", "image/png"),
        headers={"Content-Disposition": response.headers.get("content-disposition", "inline")},
    )
