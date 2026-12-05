"""All settings, read once from the environment (and `.env`). The only module that reads env vars.

Group new settings by feature and document each one in `.env.example`.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

TenantList = Annotated[tuple[str, ...], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ── Service ──────────────────────────────────────────────────────────────────────────────
    service_name: str = "gaprio-ai"
    version: str = "2.0.0"
    environment: str = "development"  # development | staging | production
    log_level: str = "INFO"
    # Shared secret: the backend sends it as X-Service-Token; we send it back to the backend
    service_token: str = ""
    default_timezone: str = "UTC"

    # ── Other Gaprio services ────────────────────────────────────────────────────────────────
    backend_url: str = "http://127.0.0.1:8000"
    corsair_url: str = "http://127.0.0.1:4000"
    redis_url: str = "redis://localhost:6379"
    weaviate_url: str = ""
    embeddings_url: str = ""
    neo4j_uri: str = ""
    neo4j_username: str = "neo4j"
    neo4j_password: str = ""
    neo4j_database: str = "neo4j"
    http_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    index_timeout_seconds: float = Field(default=3.0, gt=0, le=15)

    # ── Models (LiteLLM names) ───────────────────────────────────────────────────────────────
    deepseek_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    # small: classifier, intent, tool picking · large: planner, answers, deep Ask
    model_small: str = "deepseek/deepseek-chat"
    model_large: str = "deepseek/deepseek-chat"
    model_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    model_max_retries: int = Field(default=1, ge=0, le=3)

    # ── Ask ──────────────────────────────────────────────────────────────────────────────────
    ask_enabled: bool = True
    ask_tenants: TenantList = ()  # empty = every tenant
    ask_timeout_seconds: float = Field(default=45.0, gt=1, le=120)
    ask_max_records: int = Field(default=8, ge=1, le=20)  # live reads per answer
    ask_read_concurrency: int = Field(default=4, ge=1, le=10)
    ask_deep_max_steps: int = Field(default=6, ge=1, le=10)
    ask_memory_turns: int = Field(default=6, ge=0, le=20)
    # Ask can act: drafts become proposals the user approves (never run without approval)
    ask_actions_enabled: bool = True
    # chat: the draft is approved inside the chat (needs the backend to honour channel=chat)
    # inbox: the draft becomes a normal Actions-inbox card
    ask_actions_channel: str = "chat"
    ask_bulk_threshold: int = Field(default=10, ge=2, le=100)

    # ── Proactive ────────────────────────────────────────────────────────────────────────────
    proactive_enabled: bool = False
    proactive_tenants: TenantList = ()  # empty = every tenant with an event stream
    # events.v1 (Corsair, today) | knowledge.changed.v1 (ETL, after P1 of the architecture)
    proactive_source: str = "events.v1"
    proactive_concurrency: int = Field(default=4, ge=1, le=20)
    proactive_daily_ai_calls: int = Field(default=2000, ge=1)
    proactive_max_age_minutes: int = Field(default=360, ge=1)
    proactive_min_confidence: float = Field(default=0.6, ge=0, le=1)
    proactive_max_steps: int = Field(default=2, ge=1, le=4)
    proactive_cards_per_member_day: int = Field(default=10, ge=1, le=200)
    proactive_thread_cooldown_minutes: int = Field(default=60, ge=0)
    proactive_chat_debounce_seconds: int = Field(default=60, ge=0, le=600)

    # ── Tools ────────────────────────────────────────────────────────────────────────────────
    tools_cache_seconds: int = Field(default=300, ge=0)
    tools_max_loaded: int = Field(default=6, ge=1, le=12)

    # Comma-separated lists from env ("a,b") as well as JSON lists ('["a","b"]')
    @field_validator("ask_tenants", "proactive_tenants", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                return tuple(json.loads(text))
            return tuple(v.strip() for v in text.split(",") if v.strip())
        return value

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    def tenant_allowed(self, allowlist: tuple[str, ...], tenant_id: str) -> bool:
        return not allowlist or tenant_id in allowlist


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
