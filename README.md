# LinkedIn Agent Strategy Layer

The application runs as three HTTP services sharing PostgreSQL:

- Controller (`:8000`) schedules posts, tracks state, and coordinates services.
- LLM (`:8002`) creates the execution plan and runs topic, research, ranking, draft, and image agents.
- Connector (`:8003`) handles Telegram and LinkedIn delivery.

## Main flow

1. The controller scheduler calls LLM `POST /newpost`.
2. The LLM strategy persists a plan, and the orchestrator runs its steps sequentially with one retry per step.
3. LLM calls controller `POST /ready`; the controller sends the draft to Telegram.
4. Telegram feedback reaches controller `POST /telegram/callback`, which stores feedback and optionally calls LLM `POST /regenerate`.
5. After LinkedIn publishes, controller `POST /linkedin/posted` calls LLM `POST /nextposttime`.

## Endpoints

### LLM

- `POST /newpost` — accepts an empty JSON object and returns `202`.
- `POST /regenerate` — `{post_id, rating, feedback}`; returns `202`.
- `POST /nextposttime` — `{post_id, linkedin_status, posted_at}`.

### Controller

- `POST /pipeline/start` — starts a post-generation run.
- `POST /schedule` — replaces the durable pending job; omitted `next_run_at` means the next 9:00 AM IST.
- `POST /ready` — receives LLM completion status.
- `POST /telegram/callback` — receives approve, regenerate, or reject feedback.
- `POST /linkedin/posted` — records publication and requests the next schedule.

Install service dependencies from each service requirements file and test dependencies from `requirements-dev.txt`.

Run the isolated unit suites (the services both use the Python package name `app`):

```bash
PYTHONPATH=llm pytest -q llm/tests
PYTHONPATH=controller pytest -q controller/tests
```
