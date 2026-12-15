"""Centralized rotating file logging for musiclib."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

_CONFIGURED = False
_LOG_PATH: Path | None = None


def log_dir() -> Path:
    """Return the user-writable log directory (%APPDATA%\\musiclib on Windows)."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home()) / "musiclib"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "musiclib"
    return base


def log_path() -> Path:
    """Return the active log file path."""
    return _LOG_PATH or (log_dir() / "musiclib.log")


def setup_logging(path: str | Path | None = None, level: int = logging.INFO) -> Path | None:
    """Configure rotating file logging for the 'musiclib' logger hierarchy (idempotent)."""
    global _CONFIGURED, _LOG_PATH
    logger = logging.getLogger("musiclib")
    logger.setLevel(level)

    if _CONFIGURED and path is None:
        return _LOG_PATH

    target = Path(path) if path is not None else (log_dir() / "musiclib.log")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            str(target),
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        # Replace any prior RotatingFileHandler when re-pointed (e.g. in tests)
        for h in list(logger.handlers):
            if isinstance(h, RotatingFileHandler):
                logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        logger.addHandler(handler)
        _LOG_PATH = target
        _CONFIGURED = True
        return target
    except OSError:
        return None


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under 'musiclib'."""
    if not name.startswith("musiclib"):
        name = f"musiclib.{name}"
    return logging.getLogger(name)
