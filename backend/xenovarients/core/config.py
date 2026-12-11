"""Application settings. All configuration comes from the environment; no secrets have defaults."""

from functools import lru_cache
from os import getenv
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_DIR = Path(
    getenv("XENOVARIENTS_CONFIG_DIR") or Path(__file__).resolve().parents[3] / "configs"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = "local"
    debug: bool = False
    log_level: str = "INFO"

    # --- Database ---
    # Annotated as str, not PostgresDsn: the asyncpg scheme ("postgresql+asyncpg://")
    # is not a valid PostgresDsn, and pydantic would reject the default.
    database_url: str = Field(
        default="postgresql+asyncpg://xenovarients:xenovarients@localhost:5432/xenovarients"
    )
    # Migrations need DDL rights, so they run as the schema owner. The app connects as
    # a restricted role that is subject to Row Level Security and cannot ALTER or DROP.
    migration_database_url: str | None = None
    # The platform admin portal reads tenant-scoped tables across every tenant. The
    # application role is deliberately subject to Row Level Security, so those reads
    # need a role that can bypass it. Falls back to ``database_url`` when unset, which
    # works in development but is *not* safe in production: the portal would then run
    # on the tenant-restricted role and silently see no rows.
    platform_database_url: str | None = None
    db_echo: bool = False

    # --- Redis ---
    redis_url: str = Field(default="redis://localhost:6379/0")

    # --- Documents, vectors and local AI ---
    mongo_uri: str = "mongodb://localhost:57017"
    mongo_db_name: str = "xenovarients"
    mongo_trace_ttl_seconds: int = 30 * 24 * 3600
    vector_backend: str = "pgvector"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection_name: str = "xenodesk_chunks"
    neo4j_uri: str | None = None
    neo4j_user: str = "neo4j"
    neo4j_password: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    llm_chat_model: str = "qwen2.5:7b"
    market_intelligence_chat_model: str | None = None
    embedding_model: str = "bge-m3"
    embedding_dim: int = 1024
    retrieval_top_k: int = 8
    retrieval_min_score: float = 0.35
    llm_max_concurrency: int = 2

    # --- Workspace MCP Host (opt-in; disabled by default) ---
    mcp_client_enabled: bool = False
    mcp_base_url: str = "http://127.0.0.1:8001/mcp"
    mcp_call_timeout_seconds: float = 5.0
    mcp_rate_limit_per_minute: int = 30
    mcp_rate_limit_fail_closed: bool = False

    # --- OpenTelemetry & Metrics (opt-in) ---
    otel_enabled: bool = False
    otel_service_name: str = "xenodesk-api"
    otel_exporter_otlp_endpoint: str | None = None
    worker_metrics_port: int = 9101

    # --- Supplier Quote Uploads & Staging ---
    quote_storage_dir: str = "/tmp/xenodesk-quotes"
    quote_max_bytes: int = 5 * 1024 * 1024
    quote_max_pixels: int = 25_000_000
    quote_ocr_timeout_seconds: float = 15.0
    quote_retention_hours: int = 24

    # --- Auth ---
    # No default: a missing secret must fail loudly, not silently fall back to a known value.
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 30
    refresh_token_ttl_days: int = 14

    # --- Provider secrets (optional until the corresponding feature is enabled) ---
    meta_app_secret: str | None = None
    meta_app_id: str | None = None
    meta_verify_token: str | None = None
    meta_page_access_token: str | None = None
    meta_ad_library_token: str | None = None
    public_webhook_base_url: str | None = None
    inbound_media_storage_dir: str = "/tmp/xenodesk-inbound-media"
    inbound_media_max_bytes: int = 25 * 1024 * 1024
    inbound_media_timeout_seconds: float = 20.0
    ollama_vision_model: str | None = None
    whisper_command: str | None = None
    sms_gateway_key: str | None = None
    email_api_key: str | None = None
    email_from_domain: str | None = None
    restock_smtp_host: str | None = None
    restock_smtp_port: int = Field(default=587, ge=1, le=65535)
    restock_smtp_starttls: bool = True
    restock_smtp_user: str | None = None
    restock_smtp_password: str | None = None
    restock_email_from: str | None = None
    llm_api_key: str | None = None
    llm_model: str = "claude-sonnet-4-5"
    influencer_suggestions_enabled: bool = False

    # --- Webhook signature verification ---
    webhook_timestamp_tolerance_seconds: int = 300
    #: Secret the payment providers sign their webhooks with. Falls back to
    #: ``jwt_secret`` so a development setup works without extra configuration,
    #: but a real deployment should set it separately: rotating the JWT secret
    #: would otherwise invalidate every provider webhook signature at once.
    payment_webhook_secret: str | None = None

    # --- Optional third-party MCP capabilities ---
    # Unset means "not integrated": the matching tool reports available: false with a
    # reason instead of inventing a value. See docs/future implementation/future-mcp-plan.md.
    mcp_outbound_gateway_url: str | None = None
    mcp_outbound_gateway_token: str | None = None
    mcp_demand_signal_url: str | None = None
    mcp_demand_signal_token: str | None = None
    mcp_social_listening_url: str | None = None
    mcp_social_listening_token: str | None = None
    mcp_analytics_export_url: str | None = None
    mcp_analytics_export_token: str | None = None

    # --- Outbound delivery ---
    max_delivery_attempts: int = 3
    delivery_retry_base_seconds: int = 30

    # --- Outbound rate limits (sends per business per channel per minute) ---
    # Zero means "use the built-in default for that channel".
    rate_limit_email: int = 0
    rate_limit_sms: int = 0
    rate_limit_messenger: int = 0
    rate_limit_whatsapp: int = 0

    # --- Business defaults (OD-02, OD-08) ---
    default_timezone: str = "Asia/Dhaka"
    default_currency: str = "BDT"
    review_delay_days: int = 3
    review_send_window_start: str = "09:00"
    review_send_window_end: str = "20:00"
    review_reply_window_days: int = 14

    @field_validator("jwt_secret")
    @classmethod
    def _reject_weak_secret(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("jwt_secret must be at least 32 characters")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def payment_webhook_secret_value(self) -> str:
        """The secret payment webhooks are verified against."""
        return self.payment_webhook_secret or self.jwt_secret


@lru_cache
def get_settings() -> Settings:
    return Settings()
