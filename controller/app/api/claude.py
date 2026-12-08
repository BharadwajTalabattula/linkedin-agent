from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core.config import settings

router = APIRouter(prefix="/claude", tags=["claude"])
LLM_ENV_PATH = Path(__file__).resolve().parent.parent.parent.parent / "llm" / ".env"


class ClaudeConfigPayload(BaseModel):
    api_key: str
    workspace_id: str = ""


def read_env_value(path: Path, name: str) -> str:
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    return ""


def upsert_env_values(path: Path, values: dict[str, str]) -> None:
    existing_lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    updated = set()
    new_lines = []

    for line in existing_lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key in values:
            new_lines.append(f"{key}={values[key]}")
            updated.add(key)
        else:
            new_lines.append(line)

    for key, value in values.items():
        if key not in updated:
            new_lines.append(f"{key}={value}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@router.get("/status")
def get_claude_status():
    api_key = read_env_value(LLM_ENV_PATH, "ANTHROPIC_API_KEY")
    workspace_id = read_env_value(LLM_ENV_PATH, "ANTHROPIC_WORKSPACE_ID")
    return {
        "is_configured": bool(api_key),
        "masked_key": f"{api_key[:7]}...{api_key[-4:]}" if len(api_key) > 11 else None,
        "workspace_configured": bool(workspace_id),
        "workspace_id": workspace_id,
    }


@router.post("/config")
def save_claude_config(payload: ClaudeConfigPayload):
    api_key = payload.api_key.strip()
    workspace_id = payload.workspace_id.strip()
    if not api_key:
        api_key = read_env_value(LLM_ENV_PATH, "ANTHROPIC_API_KEY")
    if not api_key:
        raise HTTPException(status_code=400, detail="Claude API key is required.")

    upsert_env_values(
        LLM_ENV_PATH,
        {
            "ANTHROPIC_API_KEY": api_key,
            "ANTHROPIC_WORKSPACE_ID": workspace_id,
            "DATABASE_URL": settings.database_url,
        },
    )
    return {"status": "saved", "message": "Claude API key saved for the LLM service."}
