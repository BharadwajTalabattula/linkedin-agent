import httpx
from fastapi import APIRouter, HTTPException

from app.core.config import settings


router = APIRouter(prefix="/ranking", tags=["ranking"])


@router.post("/run")
async def run_ranking():
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            response = await client.post(f"{settings.llm_url}/ranking/run")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach the LLM service.") from exc

    try:
        data = response.json()
    except ValueError:
        data = {"detail": "The LLM service returned an invalid response."}

    if not response.is_success:
        raise HTTPException(status_code=response.status_code, detail=data.get("detail", "Ranking failed."))
    return data
