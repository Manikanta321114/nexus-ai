"""Application configuration and security startup guards for NEXUS AI."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = BASE_DIR / "storage"
UPLOADS_DIR = STORAGE_DIR / "uploads"
GENERATED_DIR = STORAGE_DIR / "generated"
THUMBS_DIR = STORAGE_DIR / "thumbs"
DEFAULT_DB_PATH = STORAGE_DIR / "nexus.db"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    nexus_host: str = Field(default="127.0.0.1", alias="NEXUS_HOST")
    nexus_port: int = Field(default=8000, alias="NEXUS_PORT")
    nexus_auth_mode: Literal["local_dev", "password_auth"] = Field(
        default="local_dev", alias="NEXUS_AUTH_MODE"
    )
    nexus_master_key: str = Field(default="", alias="NEXUS_MASTER_KEY")
    nexus_session_secret: str = Field(default="", alias="NEXUS_SESSION_SECRET")
    nexus_cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        alias="NEXUS_CORS_ORIGINS",
    )
    nexus_max_upload_mb: int = Field(default=10, ge=1, le=50, alias="NEXUS_MAX_UPLOAD_MB")
    nexus_rate_limit_per_minute: int = Field(
        default=60, ge=5, le=600, alias="NEXUS_RATE_LIMIT_PER_MINUTE"
    )
    nexus_allow_private_compat_urls: bool = Field(
        default=False, alias="NEXUS_ALLOW_PRIVATE_COMPAT_URLS"
    )
    nexus_cookie_secure: Literal["auto", "true", "false"] = Field(
        default="auto", alias="NEXUS_COOKIE_SECURE"
    )

    # Optional environment-seeded provider credentials (never returned to frontend)
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    hf_token: str = Field(default="", alias="HF_TOKEN")
    custom_compat_api_key: str = Field(default="", alias="CUSTOM_COMPAT_API_KEY")
    custom_compat_base_url: str = Field(default="", alias="CUSTOM_COMPAT_BASE_URL")

    # Test / runtime path overrides
    database_url_override: str = Field(default="", alias="NEXUS_DATABASE_URL")
    vault_dir_override: str = Field(default="", alias="NEXUS_VAULT_DIR")

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.nexus_cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.nexus_max_upload_mb * 1024 * 1024

    @property
    def active_storage_dir(self) -> Path:
        return Path(self.vault_dir_override) if self.vault_dir_override else STORAGE_DIR

    @property
    def active_uploads_dir(self) -> Path:
        return self.active_storage_dir / "uploads"

    @property
    def active_generated_dir(self) -> Path:
        return self.active_storage_dir / "generated"

    @property
    def active_thumbs_dir(self) -> Path:
        return self.active_storage_dir / "thumbs"

    @property
    def database_url(self) -> str:
        if self.database_url_override:
            return self.database_url_override
        db_file = self.active_storage_dir / "nexus.db"
        return f"sqlite+aiosqlite:///{db_file.as_posix()}"


def is_loopback_host(host: str) -> bool:
    """Return True only when the bind address is strictly loopback."""
    normalized = host.strip().lower()
    if normalized in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def enforce_deployment_auth_guard(settings: Settings) -> None:
    """Refuse non-loopback startup unless explicit authentication mode is active."""
    if not is_loopback_host(settings.nexus_host) and settings.nexus_auth_mode == "local_dev":
        raise RuntimeError(
            "Security Guard: Binding NEXUS_HOST beyond loopback requires "
            "NEXUS_AUTH_MODE=password_auth. Refusing unauthenticated public startup."
        )


def ensure_storage_dirs(settings: Settings) -> None:
    """Create local runtime storage folders safely."""
    for folder in (
        settings.active_storage_dir,
        settings.active_uploads_dir,
        settings.active_generated_dir,
        settings.active_thumbs_dir,
    ):
        folder.mkdir(parents=True, exist_ok=True)


settings = Settings()
