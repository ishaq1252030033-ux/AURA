"""FastAPI application entrypoint for AURA."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.auth import router as auth_router
from app.api.routes.conversations import router as conversations_router
from app.api.routes.documents import router as documents_router
from app.api.routes.evaluation import router as evaluation_router
from app.api.routes.extraction import router as extraction_router
from app.api.routes.health import router as health_router
from app.api.routes.models import router as models_router
from app.api.routes.runs import router as runs_router
from app.api.routes.settings import router as settings_router
from app.api.routes.state import state_router, tasks_router
from app.api.routes.tools import router as tools_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.db.session import dispose_engines, get_engine
from app.models.coordinator import PostgresInferenceCoordinator
from app.models.ollama_adapter import OllamaAdapter


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Manage explicit adapter HTTP client and DB engine cleanup on application lifecycle."""
    settings = get_settings()
    if not getattr(application.state, "inference_coordinator", None):
        application.state.inference_coordinator = PostgresInferenceCoordinator(
            engine_provider=lambda: get_engine(settings),
        )
    if not getattr(application.state, "ollama_adapter", None):
        application.state.ollama_adapter = OllamaAdapter(
            settings=settings,
            coordinator=application.state.inference_coordinator,
        )
    try:
        yield
    finally:
        await application.state.ollama_adapter.aclose()
        dispose_engines()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title=settings.aura_app_name,
        version=settings.aura_app_version,
        description=(
            "AURA — Adaptive User-aware Reasoning Assistant backend API. "
            "Provides /api/health liveness, /api/health/ready readiness, "
            "authentication, information controls, and shared Ollama diagnostics."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    register_exception_handlers(application)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Idempotency-Key"],
    )

    application.include_router(health_router, prefix="/api")
    application.include_router(auth_router, prefix="/api")
    application.include_router(settings_router, prefix="/api")
    application.include_router(conversations_router, prefix="/api")
    application.include_router(state_router, prefix="/api")
    application.include_router(tasks_router, prefix="/api")
    application.include_router(extraction_router, prefix="/api")
    application.include_router(models_router, prefix="/api")
    application.include_router(documents_router, prefix="/api")
    application.include_router(tools_router, prefix="/api")
    application.include_router(runs_router, prefix="/api")
    application.include_router(evaluation_router, prefix="/api")
    return application


app = create_app()
