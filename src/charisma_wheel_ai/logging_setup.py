"""Run log written to logs/log_record.md.

Each processed user gets step-by-step lines so a human can see what worked and
what did not. Only the per-user fields in UserRef may appear in the log. Never
log scores, message text, credentials or other secrets. Keep reasons short and
generic.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

LOGGER_NAME = "charisma_wheel_ai"
LOG_FILE_NAME = "log_record.md"
LOG_FORMAT = "- %(asctime)s | %(levelname)s | %(message)s"


@dataclass(frozen=True)
class UserRef:
    """The only per-user fields allowed in log lines."""

    session_id: str
    name: str
    email: str


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def setup_logging(log_dir: Path | str, level: int = logging.INFO) -> logging.Logger:
    """Create log_dir and attach one UTF-8 append file handler.

    Safe to call more than once: existing handlers are removed and closed first.
    """
    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)

    logger = get_logger()
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    handler = logging.FileHandler(directory / LOG_FILE_NAME, mode="a", encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    return logger


def log_user_step(
    user: UserRef,
    step: str,
    result: str,
    reason: str | None = None,
    level: int = logging.INFO,
) -> None:
    """Log one processing step for one user."""
    message = (
        f"Session={user.session_id} | Name={user.name} | Email={user.email} "
        f"| step={step} | result={result}"
    )
    if reason:
        message += f" | reason={reason}"
    get_logger().log(level, message)
