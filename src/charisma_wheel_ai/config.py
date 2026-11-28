"""Load and validate application settings from a .env file and the environment.

Error messages list variable names only, never values, so secrets such as
passwords cannot leak into logs or tracebacks.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


class ConfigError(Exception):
    """Raised when required settings are missing or invalid.

    The message names variables only. It never includes their values.
    """

    def __init__(self, missing: list[str], invalid: list[str]) -> None:
        self.missing = sorted(set(missing))
        self.invalid = sorted(set(invalid))
        parts = []
        if self.missing:
            parts.append("missing: " + ", ".join(self.missing))
        if self.invalid:
            parts.append("invalid: " + ", ".join(self.invalid))
        super().__init__("Configuration error (" + "; ".join(parts) + ")")


@dataclass(frozen=True)
class SheetSettings:
    sheet_id: str
    tab_name: str
    credentials_file: Path


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    use_ssl: bool
    from_address: str
    from_name: str


@dataclass(frozen=True)
class ImapSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    use_ssl: bool
    sent_folder: str
    sent_wait_seconds: float


@dataclass(frozen=True)
class OllamaSettings:
    host: str
    model: str


@dataclass(frozen=True)
class PathSettings:
    log_dir: Path
    pdf_output_dir: Path
    offensive_messages_dir: Path
    lock_file: Path


@dataclass(frozen=True)
class Settings:
    sheet: SheetSettings
    smtp: SmtpSettings
    imap: ImapSettings
    ollama: OllamaSettings
    paths: PathSettings


class _Reader:
    """Reads typed values and collects every problem before reporting."""

    def __init__(self, values: Mapping[str, str], base_dir: Path) -> None:
        self._values = values
        self._base_dir = base_dir
        self.missing: list[str] = []
        self.invalid: list[str] = []

    def _raw(self, name: str) -> str | None:
        value = self._values.get(name)
        if value is None:
            return None
        value = value.strip()
        return value or None

    def text(self, name: str, default: str | None = None) -> str:
        value = self._raw(name)
        if value is None:
            if default is None:
                self.missing.append(name)
                return ""
            return default
        return value

    def integer(self, name: str) -> int:
        value = self._raw(name)
        if value is None:
            self.missing.append(name)
            return 0
        try:
            return int(value)
        except ValueError:
            self.invalid.append(name)
            return 0

    def boolean(self, name: str, default: bool) -> bool:
        value = self._raw(name)
        if value is None:
            return default
        lowered = value.lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
        self.invalid.append(name)
        return default

    def non_negative_float(self, name: str, default: float) -> float:
        value = self._raw(name)
        if value is None:
            return default
        try:
            number = float(value)
        except ValueError:
            self.invalid.append(name)
            return default
        if number < 0 or number != number or number == float("inf"):
            self.invalid.append(name)
            return default
        return number

    def path(self, name: str, default: str | None = None) -> Path:
        path = Path(self.text(name, default))
        if not path.is_absolute():
            path = self._base_dir / path
        return path


def load_settings(
    env_file: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    base_dir: Path | str | None = None,
) -> Settings:
    """Build Settings from a .env file overridden by environment variables.

    A missing .env file is allowed. Relative paths resolve against base_dir
    (default: the project root). All problems are reported at once through
    ConfigError, naming variables only.
    """
    env_path = Path(env_file) if env_file is not None else DEFAULT_ENV_FILE
    values: dict[str, str] = {
        key: value
        for key, value in dotenv_values(env_path).items()
        if value is not None
    }
    values.update(os.environ if environ is None else environ)
    root = Path(base_dir) if base_dir is not None else PROJECT_ROOT

    r = _Reader(values, root)
    settings = Settings(
        sheet=SheetSettings(
            sheet_id=r.text("GOOGLE_SHEET_ID"),
            tab_name=r.text("GOOGLE_SHEET_TAB_NAME"),
            credentials_file=r.path("GOOGLE_CREDENTIALS_FILE"),
        ),
        smtp=SmtpSettings(
            host=r.text("SMTP_HOST"),
            port=r.integer("SMTP_PORT"),
            username=r.text("SMTP_USERNAME"),
            password=r.text("SMTP_PASSWORD"),
            use_ssl=r.boolean("SMTP_USE_SSL", True),
            from_address=r.text("SMTP_FROM_ADDRESS"),
            from_name=r.text("SMTP_FROM_NAME", "Demet"),
        ),
        imap=ImapSettings(
            host=r.text("IMAP_HOST"),
            port=r.integer("IMAP_PORT"),
            username=r.text("IMAP_USERNAME"),
            password=r.text("IMAP_PASSWORD"),
            use_ssl=r.boolean("IMAP_USE_SSL", True),
            sent_folder=r.text("IMAP_SENT_FOLDER", "Sent"),
            sent_wait_seconds=r.non_negative_float("IMAP_SENT_WAIT_SECONDS", 5.0),
        ),
        ollama=OllamaSettings(
            host=r.text("OLLAMA_HOST", "http://localhost:11434"),
            model=r.text("OLLAMA_MODEL", "qwen3:8b"),
        ),
        paths=PathSettings(
            log_dir=r.path("LOG_DIR", "logs"),
            pdf_output_dir=r.path("PDF_OUTPUT_DIR", "pdf_output"),
            offensive_messages_dir=r.path(
                "OFFENSIVE_MESSAGES_DIR", "offensive_ai_messages"
            ),
            lock_file=r.path("LOCK_FILE", "charisma_wheel_ai.lock"),
        ),
    )
    if r.missing or r.invalid:
        raise ConfigError(r.missing, r.invalid)
    return settings

