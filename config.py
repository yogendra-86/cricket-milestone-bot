"""Central configuration loader. Reads from .env."""
import os
import logging
from dotenv import load_dotenv

load_dotenv()


def _require(key: str) -> str:
    val = os.getenv(key, "").strip()
    if not val:
        raise RuntimeError(f"Missing required env var: {key}")
    return val


def _optional(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


# Cricket API
ENTITY_SPORT_TOKEN = _require("ENTITY_SPORT_TOKEN")
ENTITY_SPORT_BASE_URL = _optional(
    "ENTITY_SPORT_BASE_URL", "https://rest.entitysport.com/v2"
)

# Telegram
TELEGRAM_BOT_TOKEN = _require("TELEGRAM_BOT_TOKEN")

# Twilio (optional)
TWILIO_ACCOUNT_SID = _optional("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = _optional("TWILIO_AUTH_TOKEN")
TWILIO_WHATSAPP_FROM = _optional("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886")
WHATSAPP_ENABLED = bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN)

# Runtime
POLL_INTERVAL_SECONDS = int(_optional("POLL_INTERVAL_SECONDS", "12"))
DB_PATH = _optional("DB_PATH", "bot.db")
LOG_LEVEL = _optional("LOG_LEVEL", "INFO").upper()


def setup_logging() -> None:
    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # Quiet noisy libs
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING)
