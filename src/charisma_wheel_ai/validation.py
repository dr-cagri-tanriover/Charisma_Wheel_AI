"""Row validation for the Google Sheet (pure logic, no network).

Implements rules 1 to 10 of the sheet spec (see CLAUDE.md, "Decisions"):

- Only rows whose Status is "new" (trimmed, any case) are examined.
- Checks run in this order and the first one that applies decides the Status:
  field_missing, duplicate_session, field_invalid. Otherwise the row is ready.
- Duplicate sessions are looked for across ALL rows, but only "new" rows are
  ever marked.

Reasons name column headers only. They never contain cell values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

# --- Column names -----------------------------------------------------------

STATUS = "Status"
SESSION = "Session"
NAME = "Name"
EMAIL = "Email"
STRONGEST_BANK = "Strongest bank"
GROWTH_EDGE = "Growth edge"

ATTRIBUTES = (
    "Knowledge",
    "Character",
    "Story",
    "Humor",
    "Vulnerability",
    "Courage",
)

STATEMENT_COLUMNS = (
    "Knowledge: Before I speak, I know exactly who will be in the room and what they care about. (1 Never to 5 Always)",
    "Knowledge: I can explain my expertise in one sentence a stranger would understand. (1 Never to 5 Always)",
    "Knowledge: I prepare my message around what my audience needs to hear, not only what I want to say. (1 Never to 5 Always)",
    "Character: People feel my energy before I say a word. (1 Never to 5 Always)",
    "Character: When I speak, my posture and gestures support my words instead of shrinking them. (1 Never to 5 Always)",
    "Character: My voice changes pace, volume and tone, and I can hold a pause without rushing to fill it. (1 Never to 5 Always)",
    "Story: I have a few stories from my own life that I can tell on demand to make a point. (1 Never to 5 Always)",
    "Story: People repeat my stories and examples after I leave. (1 Never to 5 Always)",
    "Story: When I tell a story, I put people inside the moment so they can see it. (1 Never to 5 Always)",
    "Humor: I can bring lightness into a tense room without losing respect. (1 Never to 5 Always)",
    "Humor: I let myself be playful when I speak, not only correct. (1 Never to 5 Always)",
    "Humor: I can laugh at myself in front of others without feeling smaller. (1 Never to 5 Always)",
    "Vulnerability: I can share a mistake or a struggle when it serves my message. (1 Never to 5 Always)",
    "Vulnerability: When the moment calls for something human, I step out from behind my slides and data. (1 Never to 5 Always)",
    "Vulnerability: I can admit I don't know something without losing my authority. (1 Never to 5 Always)",
    "Courage: I speak up in rooms where it would be easier to stay quiet. (1 Never to 5 Always)",
    "Courage: I let myself be fully seen, instead of dimming my lights to fit in. (1 Never to 5 Always)",
    "Courage: I say yes to the stage, the camera or the bigger room, even when I feel nervous. (1 Never to 5 Always)",
)

# Columns that are never checked (spec rules 3 and 4).
IGNORED_COLUMNS = (
    "Language",
    "Started",
    "Completed",
    "Source",
    "Added to GetResponse",
)

# Columns that must be present in the sheet header.
EXPECTED_HEADERS = (
    STATUS,
    SESSION,
    "Started",
    "Completed",
    "Language",
    NAME,
    EMAIL,
    STRONGEST_BANK,
    GROWTH_EDGE,
    *ATTRIBUTES,
    *STATEMENT_COLUMNS,
    "Source",
    "Added to GetResponse",
)

# Columns that must be non-blank and valid, in checking order.
REQUIRED_COLUMNS = (
    SESSION,
    NAME,
    EMAIL,
    STRONGEST_BANK,
    GROWTH_EDGE,
    *ATTRIBUTES,
    *STATEMENT_COLUMNS,
)

# Status values the application may write.
STATUS_NEW = "new"
STATUS_EMAILED = "emailed"
STATUS_EMAIL_FAILED = "email_failed"
STATUS_FIELD_MISSING = "field_missing"
STATUS_FIELD_INVALID = "field_invalid"
STATUS_OFFENSIVE = "offensive_ai_content"
STATUS_DUPLICATE_SESSION = "duplicate_session"

WRITABLE_STATUSES = frozenset(
    {
        STATUS_EMAILED,
        STATUS_EMAIL_FAILED,
        STATUS_FIELD_MISSING,
        STATUS_FIELD_INVALID,
        STATUS_OFFENSIVE,
        STATUS_DUPLICATE_SESSION,
    }
)

# --- Value rules ------------------------------------------------------------

MAX_NAME_LENGTH = 100

_WHOLE_NUMBER = re.compile(r"[0-9]+")
_ONE_DECIMAL_NUMBER = re.compile(r"[0-9]+(?:\.[0-9])?")
_SESSION_CHARS = re.compile(r"[A-Za-z0-9_-]+")
_EMAIL_LOCAL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+")
_EMAIL_DOMAIN = re.compile(
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}"
)
_LINE_BREAK_CHARS = frozenset("\r\n\x0b\x0c\x1c\x1d\x1e\x85  ")


def clean(value: object) -> str:
    """Trim leading and trailing spaces. None becomes an empty string."""
    return "" if value is None else str(value).strip()


def normalize_header(value: object) -> str:
    """Trim a header and treat a curly apostrophe as a straight one."""
    return clean(value).replace("’", "'")


def normalize_status(value: object) -> str:
    return clean(value).casefold()


def normalize_session(value: object) -> str:
    """Key used to compare Session values (trimmed, ignoring case)."""
    return clean(value).casefold()


def is_valid_attribute_score(text: str) -> bool:
    """Whole number or one decimal with a dot, from 0 to 100."""
    if not _ONE_DECIMAL_NUMBER.fullmatch(text):
        return False
    return 0 <= float(text) <= 100


def is_valid_statement_score(text: str) -> bool:
    """Whole number from 1 to 5."""
    if not _WHOLE_NUMBER.fullmatch(text):
        return False
    return 1 <= int(text) <= 5


def is_valid_email(text: str) -> bool:
    """Exactly one address of the shape name@domain.tld with no spaces."""
    if len(text) > 254 or text.count("@") != 1:
        return False
    local, domain = text.split("@")
    if not _EMAIL_LOCAL.fullmatch(local) or len(local) > 64:
        return False
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    return bool(_EMAIL_DOMAIN.fullmatch(domain))


def is_valid_session(text: str) -> bool:
    """Only letters, digits, hyphen and underscore."""
    return bool(_SESSION_CHARS.fullmatch(text))


def is_valid_name(raw: str) -> bool:
    """No line breaks (checked on the raw cell) and at most 100 characters."""
    if any(ch in _LINE_BREAK_CHARS for ch in raw):
        return False
    return len(raw.strip()) <= MAX_NAME_LENGTH


def attribute_name(text: str) -> str | None:
    """Return the canonical attribute name for text, or None."""
    wanted = text.strip().casefold()
    for attribute in ATTRIBUTES:
        if attribute.casefold() == wanted:
            return attribute
    return None


# --- Data model -------------------------------------------------------------


@dataclass(frozen=True)
class SheetRow:
    """One data row. number is the sheet row number (the header is row 1)."""

    number: int
    cells: dict[str, str]

    def get(self, column: str) -> str:
        return self.cells.get(column, "")


class Outcome(Enum):
    READY = "ready"
    FIELD_MISSING = STATUS_FIELD_MISSING
    DUPLICATE_SESSION = STATUS_DUPLICATE_SESSION
    FIELD_INVALID = STATUS_FIELD_INVALID


@dataclass(frozen=True)
class ValidRow:
    """Parsed values of a row that passed every check."""

    session: str
    name: str
    email: str
    strongest_bank: str
    growth_edge: str
    attribute_scores: dict[str, float]
    statement_scores: dict[str, int] = field(repr=False)


@dataclass(frozen=True)
class RowResult:
    """Decision for one row whose Status is "new".

    reason is short and generic and never contains cell values.
    """

    row_number: int
    outcome: Outcome
    reason: str
    session: str
    name: str
    email: str
    valid: ValidRow | None = None

    @property
    def new_status(self) -> str | None:
        """Status to write, or None when the row is ready for processing."""
        if self.outcome is Outcome.READY:
            return None
        return self.outcome.value


# --- Checks -----------------------------------------------------------------


def _short(column: str) -> str:
    """Short label for a column, used in reasons (no cell values)."""
    if column in STATEMENT_COLUMNS:
        attribute = column.split(":", 1)[0]
        position = STATEMENT_COLUMNS.index(column) % 3 + 1
        return f"{attribute} statement_{position}"
    return column


def _blank_columns(row: SheetRow) -> list[str]:
    return [c for c in REQUIRED_COLUMNS if not clean(row.get(c))]


def _invalid_columns(row: SheetRow) -> list[str]:
    bad: list[str] = []
    if not is_valid_session(clean(row.get(SESSION))):
        bad.append(SESSION)
    if not is_valid_name(row.get(NAME)):
        bad.append(NAME)
    if not is_valid_email(clean(row.get(EMAIL))):
        bad.append(EMAIL)
    for column in (STRONGEST_BANK, GROWTH_EDGE):
        if attribute_name(clean(row.get(column))) is None:
            bad.append(column)
    for attribute in ATTRIBUTES:
        if not is_valid_attribute_score(clean(row.get(attribute))):
            bad.append(attribute)
    for column in STATEMENT_COLUMNS:
        if not is_valid_statement_score(clean(row.get(column))):
            bad.append(column)
    return bad


def _parse(row: SheetRow) -> ValidRow:
    return ValidRow(
        session=clean(row.get(SESSION)),
        name=clean(row.get(NAME)),
        email=clean(row.get(EMAIL)),
        strongest_bank=attribute_name(clean(row.get(STRONGEST_BANK))) or "",
        growth_edge=attribute_name(clean(row.get(GROWTH_EDGE))) or "",
        attribute_scores={a: float(clean(row.get(a))) for a in ATTRIBUTES},
        statement_scores={
            c: int(clean(row.get(c))) for c in STATEMENT_COLUMNS
        },
    )


def find_duplicate_groups(rows: list[SheetRow]) -> dict[str, list[int]]:
    """Map each repeated Session key to the sheet row numbers that share it.

    Looks at every row regardless of Status. A blank Session is never a
    duplicate.
    """
    groups: dict[str, list[int]] = {}
    for row in rows:
        key = normalize_session(row.get(SESSION))
        if key:
            groups.setdefault(key, []).append(row.number)
    return {key: numbers for key, numbers in groups.items() if len(numbers) > 1}


def _join_numbers(numbers: list[int]) -> str:
    if len(numbers) == 2:
        return f"{numbers[0]} and {numbers[1]}"
    return ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"


def classify_rows(rows: list[SheetRow]) -> list[RowResult]:
    """Check every row whose Status is "new" and decide what happens to it.

    Rows with any other Status (including blank) are skipped and not returned.
    """
    duplicates = find_duplicate_groups(rows)
    results: list[RowResult] = []
    for row in rows:
        if normalize_status(row.get(STATUS)) != STATUS_NEW:
            continue
        session = clean(row.get(SESSION))
        who = {
            "row_number": row.number,
            "session": session,
            "name": clean(row.get(NAME)),
            "email": clean(row.get(EMAIL)),
        }

        blank = _blank_columns(row)
        if blank:
            results.append(
                RowResult(
                    outcome=Outcome.FIELD_MISSING,
                    reason="blank: " + ", ".join(_short(c) for c in blank),
                    **who,
                )
            )
            continue

        numbers = duplicates.get(normalize_session(session))
        if numbers:
            results.append(
                RowResult(
                    outcome=Outcome.DUPLICATE_SESSION,
                    reason="duplicate session, rows " + _join_numbers(numbers),
                    **who,
                )
            )
            continue

        invalid = _invalid_columns(row)
        if invalid:
            results.append(
                RowResult(
                    outcome=Outcome.FIELD_INVALID,
                    reason="invalid: " + ", ".join(_short(c) for c in invalid),
                    **who,
                )
            )
            continue

        results.append(
            RowResult(
                outcome=Outcome.READY,
                reason="",
                valid=_parse(row),
                **who,
            )
        )
    return results
