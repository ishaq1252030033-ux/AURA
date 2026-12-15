"""Environment-validated configuration for the AURA backend."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_API_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = (
    Path(__file__).resolve().parents[4]
    if len(Path(__file__).resolve().parents) > 4
    else _API_DIR
)
_INFRA_ENV_FILE = _REPO_ROOT / "infra" / ".env"
_API_ENV_FILE = _API_DIR / ".env"


def _normalize_postgres_url(value: str) -> str:
    """Validate and normalize PostgreSQL URLs to use psycopg3 dialect."""
    trimmed = value.strip()
    if trimmed.startswith("postgresql://"):
        return "postgresql+psycopg://" + trimmed.removeprefix("postgresql://")
    if trimmed.startswith("postgres://"):
        return "postgresql+psycopg://" + trimmed.removeprefix("postgres://")
    if not trimmed.startswith("postgresql+psycopg://"):
        raise ValueError(
            "Database URL must use PostgreSQL (postgresql:// or postgresql+psycopg://)."
        )
    return trimmed


class Settings(BaseSettings):
    """Application settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        # Load dedicated infra/.env and optional apps/api/.env; never reuse legacy root .env.
        env_file=(_INFRA_ENV_FILE, _API_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    aura_env: Literal["development", "test", "production"] = Field(
        default="development",
        description="Runtime environment identifier.",
    )
    aura_app_name: str = Field(
        default="AURA API",
        description="Service display name exposed in OpenAPI and health output.",
    )
    aura_app_version: str = Field(
        default="0.1.0",
        description="Semantic version of the backend API.",
    )
    aura_debug: bool = Field(
        default=True,
        description="Enable debug diagnostics.",
    )

    api_host: str = Field(
        default="127.0.0.1",
        description="Bind host for Uvicorn.",
    )
    api_port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        description="Bind port for Uvicorn.",
    )
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        description="Comma-separated list of allowed CORS origins.",
    )

    # Database & pooling configuration (Module 2+)
    database_url: SecretStr = Field(
        default=SecretStr(
            "postgresql+psycopg://aura_user:change_me_local_dev_password@127.0.0.1:5433/aura_db"
        ),
        description="Primary PostgreSQL connection URL (with pgvector extension).",
    )
    aura_test_database_url: SecretStr | None = Field(
        default=None,
        description="Dedicated PostgreSQL test database URL used exclusively by integration tests.",
    )
    db_connect_timeout_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="TCP/connection timeout in seconds for PostgreSQL connections.",
    )
    db_readiness_timeout_seconds: int = Field(
        default=3,
        ge=1,
        le=30,
        description="Statement/probe timeout in seconds for /api/health/ready checks.",
    )
    db_pool_size: int = Field(
        default=5,
        ge=1,
        le=100,
        description="SQLAlchemy persistent connection pool size.",
    )
    db_max_overflow: int = Field(
        default=10,
        ge=0,
        le=100,
        description="SQLAlchemy pool max overflow connections.",
    )
    db_pool_timeout_seconds: int = Field(
        default=10,
        ge=1,
        le=120,
        description="Seconds to wait for an available connection from the pool.",
    )
    db_pool_recycle_seconds: int = Field(
        default=1800,
        ge=60,
        le=86400,
        description="Seconds after which pooled database connections are recycled.",
    )
    db_echo: bool = Field(
        default=False,
        description="Log SQLAlchemy SQL statements when enabled.",
    )

    # Embedding, retrieval & document ingestion configuration (Module 2 schema + Module 7 runtime)
    embedding_model_name: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        description="Configured dense embedding model identifier.",
    )
    embedding_model_revision: str = Field(
        default="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        description="Pinned HuggingFace snapshot commit revision for reproducible vectors.",
    )
    embedding_dimension: int = Field(
        default=384,
        ge=1,
        le=4096,
        description="Vector dimension matching the configured embedding model.",
    )
    embedding_device: str = Field(
        default="cpu",
        description="Execution device for dense embeddings (CPU by default to preserve 4 GB GPU VRAM for Ollama).",
    )
    embedding_batch_size: int = Field(
        default=16,
        ge=1,
        le=128,
        description="Bounded CPU batch size when encoding document chunks or messages.",
    )
    embedding_local_files_only: bool = Field(
        default=True,
        description="Prefer pinned local HuggingFace cache over runtime network downloads.",
    )
    embedding_chunking_version: str = Field(
        default="chunk-v1.0.0",
        description="Semantic version of token-aware chunking policy.",
    )
    embedding_chunk_max_tokens: int = Field(
        default=224,
        ge=32,
        le=254,
        description="Maximum content tokens per chunk (must fit model max_seq_length=256 minus 2 special tokens).",
    )
    embedding_chunk_overlap_tokens: int = Field(
        default=32,
        ge=0,
        le=128,
        description="Token overlap between adjacent chunks.",
    )
    retrieval_default_top_k: int = Field(
        default=4,
        ge=1,
        le=20,
        description="Default top-k retrieved chunks/messages.",
    )
    retrieval_min_similarity: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity threshold (similarity = 1 - cosine_distance).",
    )
    retrieval_max_tokens: int = Field(
        default=1200,
        ge=64,
        le=4096,
        description="Maximum total token budget allocated to retrieved chunks/messages.",
    )
    retrieval_namespace_policy: Literal["owner_and_system", "owner_and_conversation"] = Field(
        default="owner_and_system",
        description="Default conversation-memory scope policy when filtering historical embeddings.",
    )
    document_storage_root: str = Field(
        default="data/uploads",
        description="Private server storage root for user-uploaded document binaries (stored under server UUIDs).",
    )
    document_max_upload_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=100 * 1024 * 1024,
        description="Maximum uploaded file size in bytes (10 MiB default).",
    )
    document_max_filename_length: int = Field(
        default=180,
        ge=16,
        le=255,
        description="Maximum allowed original display filename length.",
    )
    document_max_pdf_pages: int = Field(
        default=100,
        ge=1,
        le=1000,
        description="Maximum allowed pages in an uploaded PDF.",
    )
    document_max_extracted_chars: int = Field(
        default=500_000,
        ge=1000,
        le=5_000_000,
        description="Maximum extracted text characters per document.",
    )
    document_parse_timeout_seconds: float = Field(
        default=15.0,
        ge=1.0,
        le=120.0,
        description="Wall-clock timeout for isolated document parser subprocess.",
    )
    document_parse_memory_limit_mb: int = Field(
        default=512,
        ge=64,
        le=4096,
        description="Memory ceiling metadata enforced by the isolated document parser.",
    )
    worker_poll_interval_seconds: float = Field(
        default=1.0,
        ge=0.1,
        le=30.0,
        description="Background ingestion worker polling interval.",
    )
    worker_lease_seconds: int = Field(
        default=30,
        ge=5,
        le=300,
        description="Job lease duration in seconds before stale worker recovery.",
    )
    worker_heartbeat_interval_seconds: float = Field(
        default=8.0,
        ge=1.0,
        le=120.0,
        description="Worker lease heartbeat renewal cadence.",
    )
    worker_max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum ingestion attempts per job.",
    )
    worker_retry_backoff_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=120.0,
        description="Base exponential backoff delay between failed job attempts.",
    )
    rag_answer_max_tokens: int = Field(
        default=256,
        ge=32,
        le=1024,
        description="Bounded output ceiling for diagnostic document RAG answers.",
    )

    # AURA LangGraph & Interactive Chat Execution (Module 8+)
    aura_graph_version: str = Field(
        default="aura-graph-v1.0.0",
        description="Version identifier of the compiled 7-stage LangGraph topology.",
    )
    aura_prompt_bundle_version: str = Field(
        default="aura-prompts-v1.0.0",
        description="Semantic prompt bundle version recorded on every AURA turn run.",
    )
    aura_graph_recursion_limit: int = Field(
        default=20,
        ge=8,
        le=50,
        description="Hard upper bound on LangGraph step transitions per execution attempt.",
    )
    aura_plan_max_tokens: int = Field(
        default=256,
        ge=64,
        le=1024,
        description="Bounded token limit for the AURA Response Plan structured call.",
    )
    aura_recent_history_turns: int = Field(
        default=6,
        ge=0,
        le=24,
        description="Bounded number of prior completed messages kept for immediate conversational coreference.",
    )
    aura_chat_max_input_chars: int = Field(
        default=4000,
        ge=100,
        le=16000,
        description="Maximum length of a submitted user chat message.",
    )
    aura_sse_poll_interval_seconds: float = Field(
        default=0.15,
        ge=0.05,
        le=2.0,
        description="Poll interval for streaming newly persisted run_events over SSE.",
    )
    aura_sse_keepalive_seconds: float = Field(
        default=10.0,
        ge=2.0,
        le=60.0,
        description="SSE heartbeat comment interval when waiting for worker progress.",
    )
    aura_stream_flush_chars: int = Field(
        default=24,
        ge=1,
        le=256,
        description="Batch threshold in characters before flushing streamed deltas to run_events.",
    )
    aura_stream_flush_interval_ms: int = Field(
        default=150,
        ge=20,
        le=2000,
        description="Maximum elapsed milliseconds before flushing buffered streamed deltas.",
    )

    # Baseline Pipelines (S1-S4) Configuration (Module 9+)
    baseline_prompt_bundle_version: str = Field(
        default="base-v1.0.0",
        description="Semantic context/bundle version prefix recorded on baseline (S1-S4) runs.",
    )
    s2_history_max_messages: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Maximum number of prior completed messages (NOT turns) included in S2 context.",
    )
    s3_retrieval_namespace_policy: str = Field(
        default="owner_and_conversation",
        description="Retrieval namespace policy for S3 conversation memory (own conversation by default).",
    )
    s4_profile_schema_version: str = Field(
        default="s4-profile-v1.0.0",
        description="Version tag recorded inside S4 frozen profile hashes and snapshots.",
    )

    # Ollama model adapter & inference coordination configuration (Module 4+)
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        description="Server-configured HTTP(S) base URL for the local Ollama runtime.",
    )
    ollama_dev_model: str = Field(
        default="qwen2.5:1.5b",
        description="Default Ollama model tag used during development.",
    )
    ollama_experiment_model: str = Field(
        default="qwen2.5:3b",
        description="Primary Ollama model tag used for benchmark experiments.",
    )
    ollama_active_model: str = Field(
        default="qwen2.5:1.5b",
        description="Currently selected Ollama model tag.",
    )
    ollama_temperature: float = Field(
        default=0.2,
        ge=0.0,
        le=2.0,
        description="Shared deterministic sampling temperature.",
    )
    ollama_num_ctx: int = Field(
        default=6144,
        ge=512,
        le=32768,
        description="Shared model context window ceiling in tokens.",
    )
    ollama_max_tokens: int = Field(
        default=2048,
        ge=16,
        le=8192,
        description="Shared maximum generated output tokens (num_predict).",
    )
    ollama_seed: int | None = Field(
        default=42,
        ge=0,
        description="Optional fixed RNG seed for reproducible model calls.",
    )
    ollama_keep_alive: str = Field(
        default="5m",
        description="Duration Ollama keeps loaded weights resident in memory (e.g. '5m', '0').",
    )
    ollama_timeout_seconds: int = Field(
        default=120,
        ge=1,
        le=600,
        description="Legacy/overall Ollama request timeout ceiling in seconds.",
    )
    ollama_connect_timeout_seconds: float = Field(
        default=5.0,
        ge=0.5,
        le=60.0,
        description="TCP connect timeout in seconds for Ollama HTTP requests.",
    )
    ollama_read_timeout_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=300.0,
        description="Per-chunk idle read timeout in seconds for streaming Ollama calls.",
    )
    ollama_total_timeout_seconds: float = Field(
        default=120.0,
        ge=5.0,
        le=600.0,
        description="Total end-to-end inference deadline in seconds per attempt.",
    )
    ollama_max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Bounded pre-output transport retries for transient Ollama failures.",
    )
    ollama_structured_repair_attempts: int = Field(
        default=1,
        ge=0,
        le=2,
        description="Maximum bounded repair calls when structured output fails validation.",
    )
    ollama_concurrency_limit: int = Field(
        default=1,
        ge=1,
        le=8,
        description="Maximum simultaneous active Ollama generations shared across workers.",
    )
    ollama_queue_capacity: int = Field(
        default=8,
        ge=1,
        le=64,
        description="Maximum queued callers waiting for an active generation slot.",
    )
    ollama_queue_timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="Maximum time in seconds a queued caller waits before failing.",
    )
    ollama_lease_ttl_seconds: int = Field(
        default=30,
        ge=10,
        le=300,
        description="PostgreSQL inference lease TTL before stale worker recovery.",
    )
    ollama_diagnostic_max_tokens: int = Field(
        default=64,
        ge=8,
        le=256,
        description="Bounded output budget for authenticated Settings model connection tests.",
    )
    ollama_diagnostic_rate_limit_max: int = Field(
        default=10,
        ge=1,
        le=100,
        description="Max diagnostic test-model runs per user within the rate-limit window.",
    )
    ollama_diagnostic_rate_limit_window_seconds: int = Field(
        default=60,
        ge=10,
        le=3600,
        description="Rate-limit window in seconds for Settings model connection tests.",
    )
    context_system_reserve_tokens: int = Field(
        default=384,
        ge=64,
        le=4096,
        description="Shared safety reservation for system prompt boilerplate and framing.",
    )
    context_safety_margin_ratio: float = Field(
        default=0.15,
        ge=0.0,
        le=0.5,
        description="Conservative fractional margin added to estimated token counts.",
    )
    context_chars_per_token: float = Field(
        default=3.2,
        ge=1.0,
        le=8.0,
        description="Conservative character-to-token divisor when exact tokenizer is unavailable.",
    )

    @field_validator("ollama_base_url")
    @classmethod
    def validate_ollama_base_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("OLLAMA_BASE_URL must be a valid http:// or https:// URL.")
        if parsed.username or parsed.password:
            raise ValueError("OLLAMA_BASE_URL must not embed user credentials.")
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"

    # Authentication, session, CSRF & rate-limit configuration (Module 3+)
    auth_secret_key: SecretStr = Field(
        default=SecretStr("dev-only-insecure-secret-change-in-infra-env-before-production"),
        description="HMAC secret used for CSRF token binding; must be overridden in production.",
    )
    auth_registration_enabled: bool = Field(
        default=True,
        description="Whether self-service account registration is enabled.",
    )
    auth_cookie_name: str = Field(
        default="aura_session",
        description="HttpOnly cookie name for opaque server-side session tokens.",
    )
    auth_csrf_cookie_name: str = Field(
        default="aura_csrf",
        description="Cookie name for double-submit / session-bound CSRF tokens.",
    )
    auth_cookie_path: str = Field(
        default="/api",
        description="Cookie path scope for session cookies.",
    )
    auth_cookie_samesite: Literal["lax", "strict"] = Field(
        default="lax",
        description="SameSite policy for session and CSRF cookies.",
    )
    auth_cookie_secure: bool | None = Field(
        default=None,
        description="Explicit Secure cookie flag; defaults to True in production and False in local HTTP dev.",
    )
    auth_session_idle_minutes: int = Field(
        default=120,
        ge=1,
        le=10080,
        description="Session idle timeout in minutes.",
    )
    auth_session_absolute_hours: int = Field(
        default=24,
        ge=1,
        le=720,
        description="Maximum absolute session lifetime in hours.",
    )
    auth_trusted_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
        description="Comma-separated trusted origins allowed for state-changing requests (never '*').",
    )
    trusted_proxy_cidrs: str = Field(
        default="",
        description="Comma-separated CIDRs of trusted reverse proxies allowed to supply X-Forwarded-For.",
    )
    auth_rate_limit_login_max_attempts: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Max failed/attempted login requests per rate-limit window.",
    )
    auth_rate_limit_login_window_seconds: int = Field(
        default=300,
        ge=10,
        le=86400,
        description="Login rate-limit window in seconds.",
    )
    auth_rate_limit_register_max_attempts: int = Field(
        default=5,
        ge=1,
        le=100,
        description="Max registration requests per IP per rate-limit window.",
    )
    auth_rate_limit_register_window_seconds: int = Field(
        default=900,
        ge=10,
        le=86400,
        description="Registration rate-limit window in seconds.",
    )
    argon2_time_cost: int = Field(default=2, ge=1, le=20)
    argon2_memory_cost: int = Field(default=19456, ge=4096, le=524288)
    argon2_parallelism: int = Field(default=1, ge=1, le=8)
    password_min_length: int = Field(default=10, ge=8, le=128)
    password_max_length: int = Field(default=1024, ge=64, le=4096)

    @field_validator("cors_origins", "auth_trusted_origins")
    @classmethod
    def reject_wildcard_origins(cls, value: str) -> str:
        origins = [item.strip() for item in value.split(",") if item.strip()]
        if "*" in origins:
            raise ValueError("Wildcard '*' origin is forbidden when credentialed cookies are enabled.")
        return value

    @model_validator(mode="after")
    def validate_production_auth_secret(self) -> "Settings":
        if self.aura_env == "production":
            if self.auth_cookie_secure is False:
                raise ValueError(
                    "AUTH_COOKIE_SECURE cannot be false when AURA_ENV=production; use AURA_ENV=development for local HTTP."
                )
            secret = self.auth_secret_key.get_secret_value()
            if (
                len(secret) < 32
                or secret.startswith("dev-only-")
                or secret.startswith("replace_with_")
            ):
                raise ValueError(
                    "AUTH_SECRET_KEY must be set to a random >=32-character secret in production."
                )
        return self

    @property
    def effective_cookie_secure(self) -> bool:
        """Return Secure cookie flag (True in production/HTTPS unless explicitly overridden)."""
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.aura_env == "production"

    @property
    def trusted_origin_set(self) -> set[str]:
        """Return normalized set of trusted origins (scheme + host + optional port)."""
        return {
            origin.strip().rstrip("/").lower()
            for origin in self.auth_trusted_origins.split(",")
            if origin.strip()
        }

    @property
    def trusted_proxy_cidr_list(self) -> list[str]:
        """Return configured trusted reverse proxy CIDR strings."""
        return [item.strip() for item in self.trusted_proxy_cidrs.split(",") if item.strip()]

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_database_url(cls, value: str | SecretStr) -> SecretStr:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        return SecretStr(_normalize_postgres_url(raw))

    @field_validator("aura_test_database_url", mode="before")
    @classmethod
    def validate_test_database_url(cls, value: str | SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not raw.strip():
            return None
        return SecretStr(_normalize_postgres_url(raw))

    @property
    def sqlalchemy_database_url(self) -> str:
        """Return normalized SQLAlchemy connection URL (internal use only)."""
        return self.database_url.get_secret_value()

    @property
    def sqlalchemy_test_database_url(self) -> str | None:
        """Return normalized SQLAlchemy test database URL if configured."""
        if self.aura_test_database_url is None:
            return None
        return self.aura_test_database_url.get_secret_value()

    @property
    def resolved_document_storage_root(self) -> Path:
        """Return resolved filesystem path for private user document binaries."""
        raw = Path(self.document_storage_root)
        return raw if raw.is_absolute() else (_REPO_ROOT / raw).resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        """Return parsed non-empty CORS origin strings."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated application settings."""
    return Settings()
