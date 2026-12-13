"""Application settings (Pydantic v2 / pydantic-settings).

Values come from environment variables or the project-level `.env` file.
Relative paths (e.g. STORAGE_DIR) are resolved against the repository root so
the API, the Celery worker and the scripts all agree on one storage location.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Hosts the Ollama client may talk to. Anything else would be data egress.
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Local AI ---------------------------------------------------------------
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3-vl:8b"
    ollama_timeout_seconds: float = 900.0
    ollama_num_ctx: int = 8192
    ollama_keep_alive: str = "15m"
    ollama_image_max_side: int = 1500
    ollama_max_pages: int = 4
    extraction_text_hint: bool = True

    # --- Infrastructure -----------------------------------------------------------
    database_url: str = "postgresql+psycopg://conforma:conforma@localhost:5432/conforma"
    redis_url: str = "redis://localhost:6379/0"

    # --- Storage & privacy ---------------------------------------------------------
    storage_dir: Path = Path("./storage/transient")
    max_upload_mb: int = 25
    receipt_signing_key: str = Field(default="change-me-to-a-long-random-secret", min_length=8)
    purge_sweep_minutes: int = 15

    # --- Pre-flight ----------------------------------------------------------------
    blur_threshold: float = 60.0
    native_text_min_chars: int = 30
    # Docling/RapidOCR (offline): PP-OCR language code and pre-downloaded weights folder.
    ocr_lang: str = "fr"
    docling_models_dir: Path = Path.home() / ".cache" / "docling" / "models"
    hf_hub_offline: bool = True
    render_dpi: int = 200
    render_max_side: int = 1500

    # --- API --------------------------------------------------------------------------
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- Master data ---------------------------------------------------------------------
    master_data_max_rows: int = 50_000
    master_data_stale_days: int = 7

    @field_validator("storage_dir", mode="after")
    @classmethod
    def _resolve_storage(cls, v: Path) -> Path:
        return v if v.is_absolute() else (PROJECT_ROOT / v).resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def ollama_is_local(self) -> bool:
        host = (urlparse(self.ollama_base_url).hostname or "").lower()
        return host in LOOPBACK_HOSTS


@lru_cache
def get_settings() -> Settings:
    return Settings()
