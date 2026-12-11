from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    allowed_telegram_user_id: int | None
    gemini_api_key: str
    gemini_model: str
    google_calendar_id: str
    google_credentials_file: Path
    google_token_file: Path
    timezone_name: str
    tz: ZoneInfo
    check_interval_seconds: int
    default_lead_minutes: int
    morning_summary_time: str


def _parse_optional_int(value: str | None) -> int | None:
    if not value or not value.strip():
        return None
    return int(value.strip())


def _resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else BASE_DIR / p


def load_settings() -> Settings:
    tz_name = os.getenv("TIMEZONE", "America/Guayaquil").strip() or "America/Guayaquil"
    tz = ZoneInfo(tz_name)

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        allowed_telegram_user_id=_parse_optional_int(
            os.getenv("ALLOWED_TELEGRAM_USER_ID")
        ),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite",
        google_calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary").strip()
        or "primary",
        google_credentials_file=_resolve_path(
            os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json").strip()
        ),
        google_token_file=_resolve_path(
            os.getenv("GOOGLE_TOKEN_FILE", "token.json").strip()
        ),
        timezone_name=tz_name,
        tz=tz,
        check_interval_seconds=max(
            20, int(os.getenv("CHECK_INTERVAL_SECONDS", "60").strip() or "60")
        ),
        default_lead_minutes=max(
            0, int(os.getenv("DEFAULT_LEAD_MINUTES", "10").strip() or "10")
        ),
        morning_summary_time=os.getenv("MORNING_SUMMARY_TIME", "07:30").strip(),
    )
