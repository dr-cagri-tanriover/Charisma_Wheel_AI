"""Load and validate application settings.

Secrets never live inside the project folder. Settings come from the real
environment (for example systemd EnvironmentFile) and, optionally, from an env
file whose path is passed in explicitly. There is no default .env lookup. An env
file or Google key file inside the project folder is refused.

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

# The tracked template with placeholders only. It is the one env file that may
# sit inside the project folder.
TEMPLATE_ENV_FILE_NAME = ".env.example"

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

    def secret_file_path(self, name: str) -> Path:
        """A file that holds secrets: absolute (or ~), and outside the project."""
        value = self.text(name)
        if not value:
            return Path()
        path = Path(value).expanduser()
        if not path.is_absolute() or _is_inside(path, PROJECT_ROOT):
            self.invalid.append(name)
        return path

    def path(self, name: str, default: str | None = None) -> Path:
        path = Path(self.text(name, default))
        if not path.is_absolute():
            path = self._base_dir / path
        return path


def _is_inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return False
    return True


def _collect_values(
    env_file: Path | str | None, environ: Mapping[str, str] | None
) -> dict[str, str]:
    """Env file values (if a file is given) overridden by environment variables."""
    values: dict[str, str] = {}
    if env_file is not None:
        env_path = Path(env_file).expanduser()
        if env_path.name != TEMPLATE_ENV_FILE_NAME and _is_inside(env_path, PROJECT_ROOT):
            raise ConfigError([], ["env file (must be outside the project folder)"])
        if not env_path.is_file():
            raise ConfigError([], ["env file (not found)"])
        values.update(
            {
                key: value
                for key, value in dotenv_values(env_path).items()
                if value is not None
            }
        )
    values.update(os.environ if environ is None else environ)
    return values


def load_sheet_settings(
    env_file: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> SheetSettings:
    """Load only the Google Sheet settings (used by the live check scripts).

    Same rules as load_settings (explicit env file outside the project, key file
    outside the project), but SMTP, IMAP and the other settings are not needed.
    """
    r = _Reader(_collect_values(env_file, environ), PROJECT_ROOT)
    sheet = SheetSettings(
        sheet_id=r.text("GOOGLE_SHEET_ID"),
        tab_name=r.text("GOOGLE_SHEET_TAB_NAME"),
        credentials_file=r.secret_file_path("GOOGLE_CREDENTIALS_FILE"),
    )
    if r.missing or r.invalid:
        raise ConfigError(r.missing, r.invalid)
    return sheet


def load_settings(
    env_file: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
    base_dir: Path | str | None = None,
) -> Settings:
    """Build Settings from an optional env file overridden by environment variables.

    env_file is never guessed. Pass None to use the environment only (the
    systemd service does this). A given env file must exist and must not be
    inside the project folder. GOOGLE_CREDENTIALS_FILE must be an absolute path
    (or start with ~) outside the project folder. Other relative paths (logs,
    PDFs and so on) resolve against base_dir (default: the project root).
    All problems are reported at once through ConfigError, naming variables only.
    """
    values = _collect_values(env_file, environ)
    root = Path(base_dir) if base_dir is not None else PROJECT_ROOT

    r = _Reader(values, root)
    settings = Settings(
        sheet=SheetSettings(
            sheet_id=r.text("GOOGLE_SHEET_ID"),
            tab_name=r.text("GOOGLE_SHEET_TAB_NAME"),
            credentials_file=r.secret_file_path("GOOGLE_CREDENTIALS_FILE"),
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

