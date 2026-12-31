"""Configuration and path definitions for the Auction Signal App."""

from __future__ import annotations

import os
from pathlib import Path

APP_ROOT: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = APP_ROOT / "data"
PHOTOS_DIR: Path = DATA_DIR / "photos"
DOCS_DIR: Path = DATA_DIR / "docs"
DB_PATH: Path = DATA_DIR / "auction_signal.db"
DROPBOX_DIR: Path = APP_ROOT / "경매_투입함"
FRONTEND_DIR: Path = APP_ROOT / "frontend"

OPEN_LAW_MCP_URL: str = "https://www.law.go.kr/lawmcp"
DEFAULT_RATE_LIMIT_SECONDS: float = 15.0

# Load .env from APP_ROOT if python-dotenv is installed and .env exists
_ENV_PATH: Path = APP_ROOT / ".env"
try:
    from dotenv import load_dotenv

    if _ENV_PATH.exists():
        load_dotenv(dotenv_path=_ENV_PATH, override=False)
    else:
        load_dotenv(override=False)
except ImportError:
    pass


def get_env_gemini_api_key() -> str:
    """Return GEMINI_API_KEY from environment if configured."""
    return os.getenv("GEMINI_API_KEY", "").strip()


def get_env_rate_limit_seconds() -> float:
    """Return configured rate limit interval in seconds, defaulting to 15.0."""
    raw = os.getenv("RATE_LIMIT_SECONDS", "").strip()
    if not raw:
        return DEFAULT_RATE_LIMIT_SECONDS
    try:
        value = float(raw)
        return value if value > 0 else DEFAULT_RATE_LIMIT_SECONDS
    except ValueError:
        return DEFAULT_RATE_LIMIT_SECONDS


def ensure_directories() -> None:
    """Ensure required local runtime directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DROPBOX_DIR.mkdir(parents=True, exist_ok=True)
