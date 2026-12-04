"""Centralized configuration for SalesMate AI."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_KEY_PATTERN = re.compile(
    r"(?:sk-ant-[A-Za-z0-9_-]+|AIza[A-Za-z0-9_-]+|AQ\.[A-Za-z0-9_.-]+|xkeysib-[A-Za-z0-9-]+|re_[A-Za-z0-9_]+)"
)


class SecretRedactingFilter(logging.Filter):
    """Ensure API keys never appear in application logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _KEY_PATTERN.sub("***REDACTED_API_KEY***", record.msg)
        if record.args:
            record.args = tuple(
                _KEY_PATTERN.sub("***REDACTED_API_KEY***", arg)
                if isinstance(arg, str)
                else arg
                for arg in record.args
            )
        return True


def configure_logging(level_name: str = "INFO") -> logging.Logger:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    redactor = SecretRedactingFilter()
    root_logger = logging.getLogger()
    root_logger.addFilter(redactor)
    for handler in root_logger.handlers:
        handler.addFilter(redactor)
    logger = logging.getLogger("salesmate")
    logger.addFilter(redactor)
    return logger


def _safe_int(env_name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(env_name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, value))


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    anthropic_api_key: str
    claude_model: str
    max_tokens: int
    max_history_messages: int
    request_max_chars: int
    max_tool_rounds: int
    log_level: str
    base_dir: Path
    data_dir: Path
    evaluations_dir: Path
    llm_provider: str = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    auth_required: bool = True
    demo_user_email: str = "demo.reviewer@gmail.com"
    demo_user_password: str = "SalesMate#2026"
    owner_email: str = "owner@salesmate.ai"
    owner_password: str = "OwnerAdmin#2026"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    email_from: str = ""
    email_webhook_url: str = ""
    email_webhook_secret: str = ""
    brevo_api_key: str = ""
    resend_api_key: str = ""
    db_path: Path | None = None

    @property
    def email_delivery_mode(self) -> str:
        webhook = self.email_webhook_url.strip()
        if webhook.startswith("https://") or webhook.startswith("http://"):
            return "webhook"
        if self.brevo_api_key.strip() and not self.brevo_api_key.startswith("your_"):
            return "brevo"
        if self.resend_api_key.strip() and not self.resend_api_key.startswith("your_"):
            return "resend"
        if (
            bool(self.smtp_user)
            and bool(self.smtp_password)
            and self.smtp_user != "your_gmail_address@gmail.com"
            and self.smtp_password != "your_16_char_gmail_app_password"
        ):
            return "smtp"
        return "none"

    @property
    def has_smtp_configured(self) -> bool:
        return self.email_delivery_mode != "none"

    @property
    def has_anthropic_key(self) -> bool:
        key = self.anthropic_api_key
        return bool(key) and key not in {
            "your_anthropic_api_key_here",
            "sk-ant-your-real-key-here",
        }

    @property
    def has_gemini_key(self) -> bool:
        key = self.gemini_api_key
        return bool(key) and key not in {
            "your_gemini_api_key_here",
        }

    @property
    def active_provider(self) -> str:
        pref = self.llm_provider.lower().strip()
        if pref == "gemini":
            return "gemini"
        if pref == "anthropic":
            return "anthropic"
        if self.has_anthropic_key:
            return "anthropic"
        if self.has_gemini_key:
            return "gemini"
        return "anthropic"

    @property
    def active_model(self) -> str:
        if self.active_provider == "gemini":
            return self.gemini_model
        return self.claude_model

    @property
    def has_api_key(self) -> bool:
        if self.active_provider == "gemini":
            return self.has_gemini_key
        return self.has_anthropic_key


def get_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env", override=False)
    raw_db_path = os.getenv("DB_PATH", "").strip()
    return Settings(
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514").strip()
        or "claude-sonnet-4-20250514",
        llm_provider=os.getenv("LLM_PROVIDER", "auto").strip() or "auto",
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite",
        max_tokens=_safe_int("MAX_TOKENS", 1024, 128, 4096),
        max_history_messages=_safe_int("MAX_HISTORY_MESSAGES", 16, 4, 40),
        request_max_chars=_safe_int("REQUEST_MAX_CHARS", 2000, 100, 10000),
        max_tool_rounds=5,
        log_level=os.getenv("LOG_LEVEL", "INFO").strip(),
        auth_required=os.getenv("AUTH_REQUIRED", "true").strip().lower() not in {"0", "false", "no"},
        demo_user_email=os.getenv("DEMO_USER_EMAIL", "demo.reviewer@gmail.com").strip().lower()
        or "demo.reviewer@gmail.com",
        demo_user_password=os.getenv("DEMO_USER_PASSWORD", "SalesMate#2026").strip()
        or "SalesMate#2026",
        owner_email=os.getenv("OWNER_EMAIL", "owner@salesmate.ai").strip().lower()
        or "owner@salesmate.ai",
        owner_password=os.getenv("OWNER_PASSWORD", "OwnerAdmin#2026").strip()
        or "OwnerAdmin#2026",
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
        smtp_port=_safe_int("SMTP_PORT", 587, 1, 65535),
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_password=os.getenv("SMTP_PASSWORD", "").strip(),
        smtp_from=os.getenv("SMTP_FROM", "").strip() or os.getenv("SMTP_USER", "").strip(),
        email_from=(
            os.getenv("EMAIL_FROM", "").strip()
            or os.getenv("SMTP_FROM", "").strip()
            or os.getenv("SMTP_USER", "").strip()
        ),
        email_webhook_url=os.getenv("EMAIL_WEBHOOK_URL", "").strip(),
        email_webhook_secret=os.getenv("EMAIL_WEBHOOK_SECRET", "").strip(),
        brevo_api_key=os.getenv("BREVO_API_KEY", "").strip(),
        resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
        base_dir=BASE_DIR,
        data_dir=BASE_DIR / "data",
        evaluations_dir=BASE_DIR / "evaluations",
        db_path=Path(raw_db_path).expanduser() if raw_db_path else None,
    )


settings = get_settings()
logger = configure_logging(settings.log_level)
