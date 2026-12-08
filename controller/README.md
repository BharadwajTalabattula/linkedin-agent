# Controller Service

FastAPI service running on port 8000.

- Health check: `GET /health`
- Start: `uvicorn app.main:app --reload --port 8000`

Pipeline endpoints:

- `POST /pipeline/start` starts a new LLM generation run.
- `POST /schedule` replaces the durable APScheduler job. If `next_run_at` is omitted, the next 9:00 AM IST is used.
- `POST /ready` receives LLM completion status and sends the draft to Telegram.
- `POST /telegram/callback` stores approval, regeneration, or rejection feedback.
- `POST /linkedin/posted` records publication and asks the LLM service for the next post time.

The controller stores pipeline state in `post_pipeline_state` and uses PostgreSQL as the APScheduler job store.
