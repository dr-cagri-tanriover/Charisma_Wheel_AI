"""Google Sheets access: read the sheet and safely write a Status cell.

Authentication uses a service account key file (path from
GOOGLE_CREDENTIALS_FILE) and only the Sheets scope. This module never opens the
key file unless build_sheets_service() is called by the real application.

Infrastructure problems (auth, network, API errors, a changed sheet layout)
raise SheetError. Callers leave the row as "new", log the reason and stop the
run. Error messages never contain credentials, tokens or cell values.
"""

from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .config import SheetSettings
from .validation import (
    EXPECTED_HEADERS,
    SESSION,
    STATUS,
    STATUS_NEW,
    WRITABLE_STATUSES,
    SheetRow,
    clean,
    normalize_header,
    normalize_status,
)

SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)
REQUEST_TIMEOUT_SECONDS = 30
API_RETRIES = 3


class SheetError(Exception):
    """Base class for problems that must stop the run."""


class SheetAccessError(SheetError):
    """Authentication, network or Google API failure.

    str(error) is a short one-line summary for the log. details holds extra
    one-per-line text for the person running a live check (status, reason,
    cleaned message and a hint). Neither ever contains secrets.
    """

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.details: list[str] = details or []


class SheetStructureError(SheetError):
    """The sheet header does not have the expected columns."""


class WriteResult(Enum):
    WRITTEN = "written"
    SKIPPED_ROW_CHANGED = "skipped_row_changed"


@dataclass(frozen=True)
class SheetTable:
    """The sheet as read: header (normalized) and data rows."""

    header: tuple[str, ...]
    rows: list[SheetRow]


READONLY_SCOPES = ("https://www.googleapis.com/auth/spreadsheets.readonly",)


def build_sheets_service(
    settings: SheetSettings, scopes: tuple[str, ...] = SCOPES
) -> Any:
    """Create a Sheets API client from the service account key file.

    Called only by the real application at run time. Tests pass a fake service
    to SheetClient instead. The live read check passes READONLY_SCOPES so Google
    itself refuses any write.
    """
    import google_auth_httplib2
    import httplib2
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    key_path = settings.credentials_file
    if not key_path.exists():
        raise SheetAccessError(
            f"The key file path in GOOGLE_CREDENTIALS_FILE does not exist: {key_path}"
        )
    if not key_path.is_file():
        raise SheetAccessError(
            f"The key file path in GOOGLE_CREDENTIALS_FILE is not a file: {key_path}"
        )
    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(settings.credentials_file), scopes=list(scopes)
        )
        http = google_auth_httplib2.AuthorizedHttp(
            credentials, http=httplib2.Http(timeout=REQUEST_TIMEOUT_SECONDS)
        )
        return build("sheets", "v4", http=http, cache_discovery=False)
    except Exception as exc:  # noqa: BLE001 - reported by type only
        raise SheetAccessError(
            f"Could not create the Google Sheets client ({type(exc).__name__})"
        ) from None


def column_letter(index: int) -> str:
    """Zero-based column index to A1 letters (0 -> A, 26 -> AA)."""
    if index < 0:
        raise ValueError("column index must not be negative")
    letters = ""
    number = index + 1
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _quote_tab(tab_name: str) -> str:
    return "'" + tab_name.replace("'", "''") + "'"


_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_LONG_DIGITS = re.compile(r"[0-9]{5,}")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{40,}")
_MAX_MESSAGE_LENGTH = 300


def _safe_text(text: object) -> str:
    """Remove email addresses, long numbers and token-like strings; one line, short."""
    cleaned = " ".join(str(text).split())
    cleaned = _EMAIL.sub("<email>", cleaned)
    cleaned = _LONG_DIGITS.sub("<number>", cleaned)
    cleaned = _LONG_TOKEN.sub("<redacted>", cleaned)
    if len(cleaned) > _MAX_MESSAGE_LENGTH:
        cleaned = cleaned[:_MAX_MESSAGE_LENGTH] + "..."
    return cleaned


def _google_error_fields(exc: Exception) -> tuple[str, str, str]:
    """Return (google status, first reason, message) from an API error body.

    Only these three fields are taken. The raw body, headers and anything else
    are never used. Missing fields come back as empty strings.
    """
    content = getattr(exc, "content", None)
    try:
        if isinstance(content, (bytes, bytearray)):
            content = content.decode("utf-8", errors="replace")
        error = json.loads(content)["error"] if content else {}
    except (ValueError, KeyError, TypeError):
        return "", "", ""
    if not isinstance(error, dict):
        return "", "", ""
    google_status = error.get("status")
    reason = ""
    for detail in error.get("details") or []:
        if isinstance(detail, dict) and detail.get("reason"):
            reason = str(detail["reason"])
            break
    if not reason:
        for item in error.get("errors") or []:
            if isinstance(item, dict) and item.get("reason"):
                reason = str(item["reason"])
                break
    message = error.get("message")
    return (
        _safe_text(google_status) if google_status else "",
        _safe_text(reason) if reason else "",
        _safe_text(message) if message else "",
    )


def _hint(http_status: int | None, google_status: str, reason: str, message: str) -> str:
    """Plain-language hint for the most common causes."""
    lowered = message.lower()
    if reason in ("SERVICE_DISABLED", "accessNotConfigured") or "has not been used" in lowered or "api has not been" in lowered:
        return (
            "The Google Sheets API is probably not enabled in the Cloud project that "
            "owns the service account. Enable it there (APIs and Services, Library, "
            "Google Sheets API, Enable), wait a minute and retry."
        )
    if http_status == 403 or google_status == "PERMISSION_DENIED":
        return (
            "The sheet is probably not shared with the service account. Share it with "
            "the service account's email address (the client_email field inside the key "
            "file, which you can open yourself) as Viewer or Editor. If your account is "
            "a Google Workspace one, an admin sharing restriction can also block this."
        )
    if http_status == 404:
        return "Wrong spreadsheet ID in GOOGLE_SHEET_ID, or the sheet is not visible to the service account."
    if http_status == 400:
        return "Often a wrong tab name in GOOGLE_SHEET_TAB_NAME (it must match the tab exactly)."
    if http_status == 401:
        return "The key file was rejected. It may be revoked, deleted or not a service account key."
    if http_status == 429:
        return "Too many requests. Wait a minute and retry."
    return ""


def _access_error(exc: Exception) -> SheetAccessError:
    """Turn a Google API or network error into a safe SheetAccessError."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status is None:
        name = type(exc).__name__
        details = [f"Error type: {name}"]
        if name in ("RefreshError", "TransportError"):
            details.append(
                "Hint: Google rejected the key or could not be reached. The key may be "
                "revoked or deleted, or this computer's clock may be wrong."
            )
        return SheetAccessError(name, details)
    try:
        http_status = int(status)
    except (TypeError, ValueError):
        http_status = None
    google_status, reason, message = _google_error_fields(exc)
    summary = f"Google API error (HTTP {status}"
    if google_status:
        summary += f", {google_status}"
    if reason:
        summary += f", reason={reason}"
    summary += ")"
    details = [f"HTTP status: {status}"]
    if google_status:
        details.append(f"Google status: {google_status}")
    if reason:
        details.append(f"Reason: {reason}")
    if message:
        details.append(f"Message: {message}")
    hint = _hint(http_status, google_status, reason, message)
    if hint:
        details.append(f"Hint: {hint}")
    return SheetAccessError(summary, details)


def error_lines(exc: SheetError) -> list[str]:
    """Lines to print for a failed live check: summary first, then the details."""
    lines = [f"FAILED: {exc}"]
    lines.extend(getattr(exc, "details", []))
    return lines


class SheetClient:
    """Reads the sheet and writes single Status cells."""

    def __init__(self, service: Any, sheet_id: str, tab_name: str) -> None:
        self._service = service
        self._sheet_id = sheet_id
        self._tab = tab_name

    # -- reading ------------------------------------------------------------

    def read_table(self) -> SheetTable:
        """Read the whole tab. Row 1 is the header."""
        values = self._call(
            lambda: self._service.spreadsheets()
            .values()
            .get(
                spreadsheetId=self._sheet_id,
                range=_quote_tab(self._tab),
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute(num_retries=API_RETRIES)
        ).get("values", [])
        if not values:
            raise SheetStructureError("The sheet is empty (no header row)")
        header = tuple(normalize_header(cell) for cell in values[0])
        self._check_header(header)
        rows = []
        for offset, raw in enumerate(values[1:], start=2):
            padded = list(raw) + [""] * (len(header) - len(raw))
            cells = {}
            for name, cell in zip(header, padded):
                if name:
                    cells[name] = "" if cell is None else str(cell)
            rows.append(SheetRow(number=offset, cells=cells))
        return SheetTable(header=header, rows=rows)

    @staticmethod
    def _check_header(header: tuple[str, ...]) -> None:
        wanted = [normalize_header(h) for h in EXPECTED_HEADERS]
        missing = [h for h in wanted if h not in header]
        repeated = sorted({h for h in header if h and header.count(h) > 1})
        if missing or repeated:
            parts = []
            if missing:
                parts.append("missing columns: " + "; ".join(missing))
            if repeated:
                parts.append("repeated columns: " + "; ".join(repeated))
            raise SheetStructureError("Unexpected sheet header (" + " | ".join(parts) + ")")

    # -- writing ------------------------------------------------------------

    def write_status(
        self,
        table: SheetTable,
        row_number: int,
        expected_session: str,
        new_status: str,
    ) -> WriteResult:
        """Write the Status cell of one row, but only if the row is unchanged.

        Just before writing, the Status and Session cells of that row are read
        again. The write happens only if Status is still "new" and Session is
        still the value that was checked. Otherwise nothing is written and
        SKIPPED_ROW_CHANGED is returned, so edits made by someone else are
        never overwritten. Only the Status cell is ever written.
        """
        if new_status not in WRITABLE_STATUSES:
            raise ValueError("Status value is not one the application may write")
        try:
            status_col = column_letter(table.header.index(STATUS))
            session_col = column_letter(table.header.index(SESSION))
        except ValueError:
            raise SheetStructureError("Status or Session column not found") from None

        status_cell = f"{_quote_tab(self._tab)}!{status_col}{row_number}"
        session_cell = f"{_quote_tab(self._tab)}!{session_col}{row_number}"

        # Re-read and write back to back to keep the window as short as possible.
        current = self._call(
            lambda: self._service.spreadsheets()
            .values()
            .batchGet(
                spreadsheetId=self._sheet_id,
                ranges=[status_cell, session_cell],
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute(num_retries=API_RETRIES)
        )
        status_now, session_now = self._cells_from(current)
        if normalize_status(status_now) != STATUS_NEW or clean(session_now) != clean(
            expected_session
        ):
            return WriteResult.SKIPPED_ROW_CHANGED

        self._call(
            lambda: self._service.spreadsheets()
            .values()
            .update(
                spreadsheetId=self._sheet_id,
                range=status_cell,
                valueInputOption="RAW",
                body={"values": [[new_status]]},
            )
            .execute(num_retries=API_RETRIES)
        )
        return WriteResult.WRITTEN

    @staticmethod
    def _cells_from(response: dict[str, Any]) -> tuple[str, str]:
        ranges = response.get("valueRanges", [])
        if len(ranges) != 2:
            raise SheetAccessError("Unexpected response from the Google Sheets API")
        out = []
        for value_range in ranges:
            rows = value_range.get("values") or [[""]]
            first = rows[0][0] if rows and rows[0] else ""
            out.append("" if first is None else str(first))
        return out[0], out[1]

    # -- errors -------------------------------------------------------------

    @staticmethod
    def _call(action: Any) -> dict[str, Any]:
        try:
            return action()
        except SheetError:
            raise
        except (OSError, TimeoutError, socket.timeout) as exc:
            raise SheetAccessError(f"Network error ({type(exc).__name__})") from None
        except Exception as exc:  # noqa: BLE001 - HttpError, auth errors and so on
            raise _access_error(exc) from None
