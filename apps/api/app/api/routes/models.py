"""Authenticated Ollama status, metadata probe, and bounded diagnostic routes."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.ollama_adapter import OllamaAdapter
from app.schemas.models import (
    ModelConnectionTestRequest,
    ModelConnectionTestResponse,
    ModelStatusResponse,
)
from app.services.auth import AuthContext, get_current_user, require_authenticated_csrf
from app.services.model_runs import (
    enforce_diagnostic_rate_limit,
    execute_model_connection_test,
    get_model_status_summary,
    stream_model_connection_test_events,
)
from app.db.models import User

router = APIRouter(prefix="/models", tags=["models"])


def get_ollama_adapter(request: Request) -> OllamaAdapter:
    """Retrieve the lifespan-managed shared OllamaAdapter from FastAPI app state."""
    return request.app.state.ollama_adapter


@router.get(
    "/status",
    response_model=ModelStatusResponse,
    summary="Inspect configured Ollama models, availability, metadata, and latest diagnostic",
)
async def get_models_status(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(get_ollama_adapter),
) -> ModelStatusResponse:
    """Probe Ollama server/models safely without downloading weights or running generation."""
    response.headers["Cache-Control"] = "no-store"
    return await get_model_status_summary(
        db,
        user_id=current_user.id,
        adapter=adapter,
        settings=settings,
    )


@router.post(
    "/test",
    response_model=ModelConnectionTestResponse,
    summary="Execute bounded Model connection test against configured active Ollama model",
)
async def post_model_connection_test(
    payload: ModelConnectionTestRequest,
    response: Response,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(get_ollama_adapter),
) -> ModelConnectionTestResponse:
    """Run bounded complete connection test through adapter/coordinator and persist metrics."""
    _ = payload
    response.headers["Cache-Control"] = "no-store"
    result = await execute_model_connection_test(
        db,
        user_id=auth.user.id,
        adapter=adapter,
        settings=settings,
    )
    return ModelConnectionTestResponse(
        label="Model connection test",
        reply=result.reply,
        run=result.run_summary,
    )


@router.post(
    "/test/stream",
    summary="Stream bounded Model connection test (SSE) with disconnect/Stop cancellation",
)
async def post_model_connection_test_stream(
    request: Request,
    auth: AuthContext = Depends(require_authenticated_csrf),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    adapter: OllamaAdapter = Depends(get_ollama_adapter),
) -> StreamingResponse:
    """Stream diagnostic deltas as SSE and persist measured usage or cancellation cleanly."""
    enforce_diagnostic_rate_limit(db, user_id=auth.user.id, settings=settings)
    bind_engine = db.get_bind()
    cancel_event = asyncio.Event()

    async def _watch_disconnect() -> None:
        while not cancel_event.is_set():
            if await request.is_disconnected():
                cancel_event.set()
                return
            await asyncio.sleep(0.1)

    async def _event_stream():
        watcher = asyncio.create_task(_watch_disconnect())
        try:
            async for item in stream_model_connection_test_events(
                bind_engine,
                user_id=auth.user.id,
                adapter=adapter,
                settings=settings,
                cancel_event=cancel_event,
            ):
                payload_str = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['event']}\ndata: {payload_str}\n\n"
        finally:
            cancel_event.set()
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
