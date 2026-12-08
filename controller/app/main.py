from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import httpx
from sqlalchemy import text

from app.api.connector import router as connector_router
from app.api.claude import router as claude_router
from app.api.gemini import router as gemini_router
from app.api.gathering import router as gathering_router
from app.api.images import router as images_router
from app.api.llm import router as llm_router
from app.api.profile import router as profile_router
from app.api.research import router as research_router
from app.api.ranking import router as ranking_router
from app.api.topics import router as topics_router
from app.controller.pipeline import router as pipeline_router
from app.controller.scheduler import router as scheduler_router, start_scheduler, stop_scheduler
from app.core.config import settings
from app.core.db import SessionLocal

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"

app = FastAPI(title="LinkedIn Agent Controller", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static assets for the Dashboard UI
if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")

# Include Routers
app.include_router(connector_router, prefix="/api")
app.include_router(claude_router, prefix="/api")
app.include_router(gemini_router, prefix="/api")
app.include_router(gathering_router, prefix="/api")
app.include_router(images_router, prefix="/api")
app.include_router(llm_router, prefix="/api")
app.include_router(profile_router, prefix="/api")
app.include_router(research_router, prefix="/api")
app.include_router(ranking_router, prefix="/api")
app.include_router(topics_router, prefix="/api")
app.include_router(pipeline_router)
app.include_router(scheduler_router)


@app.on_event("startup")
async def start_background_scheduler() -> None:
    start_scheduler()


@app.on_event("shutdown")
def stop_background_scheduler() -> None:
    stop_scheduler()


@app.get("/")
def get_dashboard():
    index_file = UI_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Dashboard UI not found.")
    return FileResponse(str(index_file))


@app.get("/health")
def health():
    return {"service": "controller", "status": "ok"}


class PipelineRequest(BaseModel):
    topic: Optional[str] = None


@app.get("/api/pipeline/history")
def get_pipeline_history():
    with SessionLocal() as db:
        rows = db.execute(
            text("""
                SELECT id, topic, status, current_stage, created_on, updated_on, draft_post, error_message
                FROM pipeline_monitor
                ORDER BY created_on DESC
                LIMIT 10
            """)
        ).mappings().all()
    return {"history": [dict(r) for r in rows]}


@app.post("/pipeline/run")
async def run_pipeline(request: PipelineRequest):
    # Initialize run in pipeline_monitor
    run_id = None
    try:
        with SessionLocal.begin() as db:
            result = db.execute(
                text("""
                    INSERT INTO pipeline_monitor (topic, status, current_stage)
                    VALUES (:topic, 'RUNNING', 'GATHERING')
                    RETURNING id
                """),
                {"topic": request.topic or "Auto-trending AI & Engineering topics"},
            ).first()
            if result:
                run_id = result[0]
    except Exception:
        pass

    async with httpx.AsyncClient(timeout=60) as client:
        try:
            # 1. Gathering
            gathered = (await client.post(f"{settings.gathering_url}/gather", json={"topic": request.topic})).json()
            if run_id:
                with SessionLocal.begin() as db:
                    db.execute(
                        text("UPDATE pipeline_monitor SET current_stage = 'RANKING', updated_on = NOW() WHERE id = :id"),
                        {"id": run_id},
                    )

            # 2. Ranking
            ranked = (await client.post(f"{settings.llm_url}/rank", json={"items": gathered.get("items", []), "topic": request.topic})).json()
            if run_id:
                with SessionLocal.begin() as db:
                    db.execute(
                        text("UPDATE pipeline_monitor SET current_stage = 'DRAFTING', updated_on = NOW() WHERE id = :id"),
                        {"id": run_id},
                    )

            # 3. Drafting
            draft = (await client.post(f"{settings.llm_url}/draft", json={"item": ranked.get("selected_item"), "topic": request.topic})).json()
            if run_id:
                with SessionLocal.begin() as db:
                    db.execute(
                        text("UPDATE pipeline_monitor SET current_stage = 'TELEGRAM', draft_post = :draft, updated_on = NOW() WHERE id = :id"),
                        {"id": run_id, "draft": str(draft)},
                    )

            # 4. Communication (Connector - Telegram / LinkedIn)
            delivery = (await client.post(f"{settings.connector_url}/telegram/draft", json=draft)).json()

            if run_id:
                with SessionLocal.begin() as db:
                    db.execute(
                        text("UPDATE pipeline_monitor SET status = 'COMPLETED', current_stage = 'COMPLETED', updated_on = NOW() WHERE id = :id"),
                        {"id": run_id},
                    )

            return {
                "status": "completed",
                "run_id": run_id,
                "gathering": gathered,
                "ranking": ranked,
                "draft": draft,
                "communication": delivery,
            }
        except Exception as exc:
            if run_id:
                try:
                    with SessionLocal.begin() as db:
                        db.execute(
                            text("UPDATE pipeline_monitor SET status = 'FAILED', error_message = :err, updated_on = NOW() WHERE id = :id"),
                            {"id": run_id, "err": str(exc)},
                        )
                except Exception:
                    pass
            raise HTTPException(status_code=502, detail=f"Pipeline step failed: {exc}") from exc
