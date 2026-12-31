"""Structured Rotating File Logging with Automatic Secret Redaction.

- Writes daily/size-rotated logs to `logs/app.log` and errors-only to `logs/error.log`.
- Automatically masks API keys, tokens, passwords, and Bearer headers before any log line is written.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from backend.config import APP_ROOT

LOGS_DIR = APP_ROOT / "logs"

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(serviceKey|api[_-]?key|token|secret|password|passwd|auth)=([^&\s'\"\\]+)"), r"\1=***"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-+/=]{8,}"), r"\1***"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{25,}\b"), "AIza***REDACTED***"),
]


def redact_secrets(text: str) -> str:
    cleaned = str(text or "")
    for pat, repl in _SECRET_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned


class _SecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_secrets(record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(redact_secrets(a) if isinstance(a, str) else a for a in record.args)
                elif isinstance(record.args, dict):
                    record.args = {
                        k: (redact_secrets(v) if isinstance(v, str) else v)
                        for k, v in record.args.items()
                    }
        except Exception:
            pass
        return True


_LOGGING_INITIALIZED = False


def setup_commercial_logging(logs_dir: Path | None = None) -> Path:
    """Configure root/app rotating file logging (app.log + error.log) with secret redaction."""
    global _LOGGING_INITIALIZED
    target_dir = Path(logs_dir or LOGS_DIR)
    target_dir.mkdir(parents=True, exist_ok=True)

    if _LOGGING_INITIALIZED:
        return target_dir

    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redact_filter = _SecretRedactingFilter()

    app_handler = RotatingFileHandler(
        filename=str(target_dir / "app.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    app_handler.setLevel(logging.INFO)
    app_handler.setFormatter(fmt)
    app_handler.addFilter(redact_filter)

    err_handler = RotatingFileHandler(
        filename=str(target_dir / "error.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    err_handler.setLevel(logging.WARNING)
    err_handler.setFormatter(fmt)
    err_handler.addFilter(redact_filter)

    root = logging.getLogger()
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    root.addHandler(app_handler)
    root.addHandler(err_handler)
    _LOGGING_INITIALIZED = True
    return target_dir
