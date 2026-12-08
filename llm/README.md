# Llm Service

FastAPI service running on port 8002.

- Health check: `GET /health`
- Start: `uvicorn app.main:app --reload --port 8002`

Strategy endpoints:

- `POST /newpost` returns `202` and runs the full strategy plan in the background.
- `POST /regenerate` accepts `{post_id, rating, feedback}` and runs the feedback-selected plan.
- `POST /nextposttime` accepts publication details and forwards the scheduling result to the controller.

The orchestrator records every plan step in `step_runs`, retries a failed step once, and reports completion to the controller.
