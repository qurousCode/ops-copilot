"""
Application configuration loaded from environment variables.
All configurable values must be represented here; never read os.environ directly
in business logic.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # ── Application ──────────────────────────────────────────────────────────
    APP_NAME: str = "Ops Copilot"
    APP_VERSION: str = "0.1.0"
    ENVIRONMENT: Literal["development", "staging", "production"] = "development"
    DEBUG: bool = False
    AUTH_COOKIE_NAME: str = "ops_copilot_session"
    AUTH_SESSION_TTL_HOURS: int = Field(default=12, ge=1, le=720)

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str = (
        "postgresql+psycopg2://opscopilot:opscopilot@db:5432/opscopilot"
    )
    # Async variant used by async SQLAlchemy sessions
    DATABASE_URL_ASYNC: str = (
        "postgresql+asyncpg://opscopilot:opscopilot@db:5432/opscopilot"
    )

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # ── LLM provider ─────────────────────────────────────────────────────────
    LLM_PROVIDER: Literal["gemini", "mock"] = "mock"
    GEMINI_API_KEY: str = ""

    # ── Demo / simulation ─────────────────────────────────────────────────────
    DEMO_MODE: bool = True
    # Failure injection flags (reset to False after first use)
    DEMO_FORCE_OCR_FAILURE: bool = False
    DEMO_FORCE_LLM_FAILURE: bool = False

    # ── OCR ───────────────────────────────────────────────────────────────────
    OCR_PROVIDER: Literal["trocr", "mock"] = "mock"
    OCR_MODEL: str = "microsoft/trocr-base-handwritten"
    OCR_CONFIDENCE_THRESHOLD: float = Field(default=0.6, ge=0.0, le=1.0)
    OCR_TIMEOUT_SECONDS: float = Field(default=180.0, gt=0)
    MAX_UPLOAD_BYTES: int = Field(default=10 * 1024 * 1024, gt=0)

    # ── Geocoding ─────────────────────────────────────────────────────────────
    # "nominatim" uses the free OSM geocoder; "mock" returns fixed coordinates
    GEOCODER_PROVIDER: Literal["nominatim", "mock"] = "nominatim"
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    GEOCODER_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)

    # ── File storage ──────────────────────────────────────────────────────────
    UPLOAD_DIR: str = "/app/uploads"

    # ── Routing coefficients ──────────────────────────────────────────────────
    # score = pickup_dist*COEFF_PICKUP + delivery_dist*COEFF_DELIVERY
    #         + capacity_util*COEFF_CAPACITY - priority_bonus
    ROUTING_COEFF_PICKUP: float = 1.0
    ROUTING_COEFF_DELIVERY: float = 1.0
    ROUTING_COEFF_CAPACITY: float = 0.5
    ROUTING_COEFF_WORKLOAD: float = 0.35
    ROUTING_PRIORITY_BONUS_HIGH: float = 3.0
    ROUTING_PRIORITY_BONUS_NORMAL: float = 1.0
    ROUTING_PRIORITY_BONUS_LOW: float = 0.0

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
