import secrets
from typing import Any, Optional
from zoneinfo import ZoneInfo
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_EPHEMERAL_SESSION_SECRET = secrets.token_hex(32)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BOT_USERNAME: str = "SubstiqBot"

    # Gemini
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"

    # Admin UI & Security
    ADMIN_PASSWORD: str = "admin123"
    SESSION_SECRET: str = ""
    MAX_UPLOAD_BYTES: int = 5 * 1024 * 1024  # 5 MB
    DEMO_MODE: bool = False

    @field_validator("DEMO_MODE", "ADMIN_APPROVAL_REQUIRED", mode="before")
    @classmethod
    def _empty_str_to_false(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip() == "":
            return False
        return v

    @property
    def session_secret(self) -> str:
        return self.SESSION_SECRET or _EPHEMERAL_SESSION_SECRET

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///app.db"

    # Timezone & Scheduling
    TZ: str = "Asia/Kolkata"
    REMINDER_LEAD_MINUTES: int = 5
    REMINDER_SNOOZE_MINUTES: int = 10
    CANDIDATE_TIMEOUT_MINUTES: int = 30

    # Human-in-the-loop Routing
    ADMIN_APPROVAL_REQUIRED: bool = False

    # Debug / Fast-Forward Simulation
    FAKE_NOW: Optional[str] = None

    @property
    def timezone(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.TZ)
        except Exception:
            return ZoneInfo("Asia/Kolkata")


settings = Settings()
