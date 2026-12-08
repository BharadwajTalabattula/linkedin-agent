# External Communication Service

FastAPI service running on port 8003.

- Health check: `GET /health`
- Start: `uvicorn app.main:app --reload --port 8003`
