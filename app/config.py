from typing import Optional
from zoneinfo import ZoneInfo
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Admin UI
    ADMIN_PASSWORD: str = "admin123"

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///app.db"

    # Timezone & Scheduling
    TZ: str = "Asia/Kolkata"
    REMINDER_LEAD_MINUTES: int = 5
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
