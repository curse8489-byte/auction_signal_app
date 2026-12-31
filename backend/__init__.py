"""Backend core package for the Local-First Korean Real Estate Auction Signal App."""

from .config import (
    APP_ROOT,
    DATA_DIR,
    DB_PATH,
    DEFAULT_RATE_LIMIT_SECONDS,
    DROPBOX_DIR,
    FRONTEND_DIR,
    OPEN_LAW_MCP_URL,
    ensure_directories,
)

__all__ = [
    "APP_ROOT",
    "DATA_DIR",
    "DB_PATH",
    "DEFAULT_RATE_LIMIT_SECONDS",
    "DROPBOX_DIR",
    "FRONTEND_DIR",
    "OPEN_LAW_MCP_URL",
    "ensure_directories",
]
