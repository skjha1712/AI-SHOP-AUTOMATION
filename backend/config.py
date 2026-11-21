"""Central configuration. Values come from environment variables (loaded from .env)."""
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _s(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _f(name: str, default: float) -> float:
    try:
        return float(_s(name) or default)
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    v = _s(name).lower()
    return default if not v else v in {"1", "true", "yes", "on"}


LLM_DEFAULTS = {
    # provider: (base_url, model)
    "sarvam": ("https://api.sarvam.ai/v1", "sarvam-105b"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
}


@dataclass
class Settings:
    # Twilio WhatsApp
    twilio_account_sid: str = field(default_factory=lambda: _s("TWILIO_ACCOUNT_SID"))
    twilio_auth_token: str = field(default_factory=lambda: _s("TWILIO_AUTH_TOKEN"))
    twilio_whatsapp_from: str = field(default_factory=lambda: _s("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886"))
    validate_twilio_signature: bool = field(default_factory=lambda: _b("VALIDATE_TWILIO_SIGNATURE", True))
    owner_whatsapp: str = field(default_factory=lambda: _s("OWNER_WHATSAPP"))
    public_base_url: str = field(default_factory=lambda: _s("PUBLIC_BASE_URL").rstrip("/"))

    # Sarvam (speech + optional LLM)
    sarvam_api_key: str = field(default_factory=lambda: _s("SARVAM_API_KEY"))
    stt_model: str = field(default_factory=lambda: _s("STT_MODEL", "saaras:v4"))
    stt_mode: str = field(default_factory=lambda: _s("STT_MODE", "translate"))
    tts_enabled: bool = field(default_factory=lambda: _b("TTS_ENABLED", False))
    tts_model: str = field(default_factory=lambda: _s("TTS_MODEL", "bulbul:v3"))
    tts_speaker: str = field(default_factory=lambda: _s("TTS_SPEAKER", "shubh"))

    # LLM order parser (OpenAI-compatible chat completions)
    llm_provider: str = field(default_factory=lambda: _s("LLM_PROVIDER", "sarvam").lower())
    llm_api_key: str = field(default_factory=lambda: _s("LLM_API_KEY"))
    llm_base_url: str = field(default_factory=lambda: _s("LLM_BASE_URL"))
    llm_model: str = field(default_factory=lambda: _s("LLM_MODEL"))
    llm_reasoning_effort: str = field(default_factory=lambda: _s("LLM_REASONING_EFFORT", "low"))

    # Shop details (printed on the GST invoice)
    shop_name: str = field(default_factory=lambda: _s("SHOP_NAME", "Sharma Kirana Store"))
    shop_address: str = field(default_factory=lambda: _s("SHOP_ADDRESS", "12, Main Bazaar, Lajpat Nagar, New Delhi 110024"))
    shop_gstin: str = field(default_factory=lambda: _s("SHOP_GSTIN", "07ABCDE1234F1Z5"))
    shop_state: str = field(default_factory=lambda: _s("SHOP_STATE", "Delhi"))
    shop_state_code: str = field(default_factory=lambda: _s("SHOP_STATE_CODE", "07"))
    shop_phone: str = field(default_factory=lambda: _s("SHOP_PHONE", "+91 98100 00000"))
    shop_upi_id: str = field(default_factory=lambda: _s("SHOP_UPI_ID"))

    # Agent behaviour
    confidence_threshold: float = field(default_factory=lambda: _f("CONFIDENCE_THRESHOLD", 0.75))
    duplicate_window_minutes: float = field(default_factory=lambda: _f("DUPLICATE_WINDOW_MINUTES", 10))
    default_credit_days: float = field(default_factory=lambda: _f("DEFAULT_CREDIT_DAYS", 1))
    # >0 makes every payment due this many minutes after the order (demo mode)
    demo_payment_due_minutes: float = field(default_factory=lambda: _f("DEMO_PAYMENT_DUE_MINUTES", 2))
    reminder_check_seconds: float = field(default_factory=lambda: _f("REMINDER_CHECK_SECONDS", 60))
    max_reminders: int = field(default_factory=lambda: int(_f("MAX_REMINDERS", 1)))
    reminder_repeat_minutes: float = field(default_factory=lambda: _f("REMINDER_REPEAT_MINUTES", 60))
    daily_summary_time: str = field(default_factory=lambda: _s("DAILY_SUMMARY_TIME", "21:00"))
    low_stock_threshold: float = field(default_factory=lambda: _f("LOW_STOCK_THRESHOLD", 5))
    minutes_saved_per_order: float = field(default_factory=lambda: _f("MINUTES_SAVED_PER_ORDER", 5))
    minutes_saved_per_reminder: float = field(default_factory=lambda: _f("MINUTES_SAVED_PER_REMINDER", 2))
    timezone: str = field(default_factory=lambda: _s("TIMEZONE", "Asia/Kolkata"))
    scheduler_enabled: bool = field(default_factory=lambda: _b("SCHEDULER_ENABLED", True))

    # Storage
    data_dir: Path = field(default_factory=lambda: Path(_s("DATA_DIR") or ROOT / "data"))
    api_url: str = field(default_factory=lambda: _s("API_URL", "http://localhost:8000").rstrip("/"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "dukaandost.db"

    @property
    def invoice_dir(self) -> Path:
        return self.data_dir / "invoices"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def twilio_enabled(self) -> bool:
        return bool(self.twilio_account_sid and self.twilio_auth_token)

    @property
    def llm(self) -> tuple[str, str, str] | None:
        """(base_url, api_key, model) or None when no LLM is configured."""
        if self.llm_provider in {"", "none", "rules"}:
            return None
        base, model = LLM_DEFAULTS.get(self.llm_provider, ("", ""))
        key = self.llm_api_key or (self.sarvam_api_key if self.llm_provider == "sarvam" else "")
        base = self.llm_base_url or base
        model = self.llm_model or model
        if not (key and base and model):
            return None
        return base.rstrip("/"), key, model


settings = Settings()


def now() -> datetime:
    """Current shop-local time, naive (stored as 'YYYY-MM-DD HH:MM:SS')."""
    return datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None, microsecond=0)


def ts(dt: datetime | None = None) -> str:
    return (dt or now()).strftime("%Y-%m-%d %H:%M:%S")
