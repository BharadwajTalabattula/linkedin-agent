from uuid import uuid4

import pytest

from app.agents import orchestrator


@pytest.mark.asyncio
async def test_failed_step_retries_once_then_stops(monkeypatch):
    plan = {
        "plan_id": str(uuid4()),
        "post_id": str(uuid4()),
        "trigger": "new",
        "steps": ["topic", "research"],
        "reason": "test",
        "params": {},
    }
    attempts = []

    monkeypatch.setattr(orchestrator, "_initialize_step_runs", lambda _plan: None)
    monkeypatch.setattr(orchestrator, "_mark_step_running", lambda *_args: None)
    monkeypatch.setattr(orchestrator, "_mark_step_done", lambda *_args: None)
    monkeypatch.setattr(orchestrator, "_mark_step_failed", lambda *_args: None)

    async def failing_step(step, _plan):
        attempts.append(step)
        raise RuntimeError("provider unavailable")

    async def controller_notification(*_args):
        return False

    monkeypatch.setattr(orchestrator, "_run_step", failing_step)
    monkeypatch.setattr(orchestrator, "_notify_controller", controller_notification)

    result = await orchestrator.run(plan)

    assert result["status"] == "failed"
    assert result["failed_step"] == "topic"
    assert result["completed_steps"] == []
    assert attempts == ["topic", "topic"]

