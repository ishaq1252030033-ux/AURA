# AURA Backend (`apps/api`)

FastAPI backend for AURA.

## Module 0 Commands (Windows PowerShell)

```powershell
cd d:\AURA\apps\api
python -m uv sync --frozen
python -m uv run pytest
python -m uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Endpoints in Module 0:
- `GET /api/health` — API liveness check (does not require PostgreSQL or Ollama)
- `GET /docs` — Swagger UI OpenAPI documentation
- `GET /redoc` — ReDoc OpenAPI documentation
