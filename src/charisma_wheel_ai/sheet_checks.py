"""Read the sheet, check every "new" row and mark the ones that fail.

This is the production entry point for the sheet checks. The deployed app and
the owner-run live scripts both call check_and_mark_rows(). The live scripts may
only limit the scope (which rows may be written) or ask for a dry run. They never
use separate logic or hard-coded results.

For each "new" row the checks of validation.classify_rows() decide:
field_missing, duplicate_session, field_invalid, or ready. Rows that fail are
marked in the sheet (Status cell only, re-checked just before writing) and
logged. Rows that are ready are returned for the next steps of the run.

The checks always look at the WHOLE sheet (duplicates included). A scope only
limits which rows are written and returned.

Infrastructure failures are logged and raised as SheetError, which stops the
run and leaves the row as "new".
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum

from .logging_setup import UserRef, clean_log_value, log_run_event, log_user_step
from .sheets import SheetClient, SheetError, SheetTable, WriteResult
from .validation import (
    STATUS,
    Outcome,
    RowResult,
    classify_rows,
    normalize_session,
    normalize_status,
)

TEST_SESSION_PREFIX = "TEST-"


@dataclass(frozen=True)
class RowScope:
    """Limits which rows may be written and returned. None means every row."""

    session_prefix: str | None = None
    session: str | None = None
    first_row: int | None = None
    last_row: int | None = None

    def allows(self, result: RowResult) -> bool:
        if self.session_prefix is not None and not result.session.startswith(
            self.session_prefix
        ):
            return False
        if self.session is not None and normalize_session(
            result.session
        ) != normalize_session(self.session):
            return False
        if self.first_row is not None and result.row_number < self.first_row:
            return False
        if self.last_row is not None and result.row_number > self.last_row:
            return False
        return True


def parse_row_range(text: str) -> tuple[int, int]:
    """Parse "7" or "5-9" into (first, last). Row 1 is the header, so start at 2."""
    match = re.fullmatch(r"\s*([0-9]+)\s*(?:-\s*([0-9]+)\s*)?", text)
    if not match:
        raise ValueError("rows must look like 7 or 5-9")
    first = int(match.group(1))
    last = int(match.group(2)) if match.group(2) else first
    if first < 2 or last < first:
        raise ValueError("rows must start at 2 or later and not run backwards")
    return first, last


def make_test_scope(session: str | None = None, rows: str | None = None) -> RowScope:
    """Scope for live tests: only rows whose Session starts with TEST- can be written."""
    if session is None and rows is None:
        raise ValueError("give --session and/or --rows to limit the scope")
    if session is not None and not session.strip().startswith(TEST_SESSION_PREFIX):
        raise ValueError(f"the Session must start with {TEST_SESSION_PREFIX}")
    first = last = None
    if rows is not None:
        first, last = parse_row_range(rows)
    return RowScope(
        session_prefix=TEST_SESSION_PREFIX,
        session=session.strip() if session else None,
        first_row=first,
        last_row=last,
    )


class Action(Enum):
    READY = "ready"
    WRITTEN = "written"
    WOULD_WRITE = "would_write"
    SKIPPED_ROW_CHANGED = "skipped_row_changed"
    OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True)
class RowAction:
    """What happened (or would happen) to one "new" row."""

    row_number: int
    session: str
    outcome: Outcome
    reason: str
    action: Action
    status: str | None


@dataclass
class CheckSummary:
    """What happened in one pass over the sheet."""

    table: SheetTable
    dry_run: bool = False
    ready: list[RowResult] = field(default_factory=list)
    marked: dict[str, int] = field(default_factory=dict)
    skipped_row_changed: int = 0
    actions: list[RowAction] = field(default_factory=list)


_STEP_FOR_OUTCOME = {
    Outcome.FIELD_MISSING: "check_blank_fields",
    Outcome.DUPLICATE_SESSION: "duplicate_check",
    Outcome.FIELD_INVALID: "check_field_values",
}


def check_and_mark_rows(
    client: SheetClient,
    scope: RowScope | None = None,
    dry_run: bool = False,
) -> CheckSummary:
    """Run the row checks and mark failing rows. Raises SheetError on failure.

    scope limits which rows are written and returned (the checks still look at
    the whole sheet). dry_run decides everything the same way but writes nothing.
    """
    try:
        table = client.read_table()
    except SheetError as exc:
        log_run_event("read_sheet", "failed", reason=str(exc), level=logging.ERROR)
        raise

    results = classify_rows(table.rows)
    log_run_event("read_sheet", "ok", reason=f"{len(results)} new rows")
    summary = CheckSummary(table=table, dry_run=dry_run)

    for result in results:
        if scope is not None and not scope.allows(result):
            summary.actions.append(_action(result, Action.OUT_OF_SCOPE))
            continue

        user = UserRef(result.session, result.name, result.email)
        if result.outcome is Outcome.READY:
            log_user_step(user, "validate_row", "ok", reason=f"row {result.row_number}")
            summary.ready.append(result)
            summary.actions.append(_action(result, Action.READY))
            continue

        log_user_step(
            user,
            _STEP_FOR_OUTCOME[result.outcome],
            "failed",
            reason=f"row {result.row_number}, {result.reason}",
            level=logging.WARNING,
        )
        if dry_run:
            log_user_step(
                user,
                "write_status",
                "dry_run",
                reason=f"row {result.row_number}, would write {result.new_status}",
            )
            summary.actions.append(_action(result, Action.WOULD_WRITE))
            continue

        try:
            written = client.write_status(
                table, result.row_number, result.session, result.new_status
            )
        except SheetError as exc:
            log_user_step(
                user,
                "write_status",
                "failed",
                reason=f"row {result.row_number}, {exc}",
                level=logging.ERROR,
            )
            raise

        if written is WriteResult.WRITTEN:
            summary.marked[result.new_status] = summary.marked.get(result.new_status, 0) + 1
            log_user_step(
                user,
                "write_status",
                "ok",
                reason=f"row {result.row_number}, {result.new_status}",
            )
            summary.actions.append(_action(result, Action.WRITTEN))
        else:
            summary.skipped_row_changed += 1
            log_user_step(
                user,
                "write_status",
                "skipped",
                reason=f"row {result.row_number}, row changed since it was read",
                level=logging.WARNING,
            )
            summary.actions.append(_action(result, Action.SKIPPED_ROW_CHANGED))
    return summary


def _action(result: RowResult, action: Action) -> RowAction:
    return RowAction(
        row_number=result.row_number,
        session=result.session,
        outcome=result.outcome,
        reason=result.reason,
        action=action,
        status=result.new_status,
    )


_ACTION_TEXT = {
    Action.READY: "ready, nothing to write",
    Action.WRITTEN: "wrote {status}",
    Action.WOULD_WRITE: "would write {status} (dry run)",
    Action.SKIPPED_ROW_CHANGED: "skipped, row changed since it was read",
    Action.OUT_OF_SCOPE: "out of scope, not written",
}


def summary_lines(summary: CheckSummary) -> list[str]:
    """Safe printable summary. No names, emails or scores, only Session IDs and column names."""
    counts: dict[str, int] = {}
    for row in summary.table.rows:
        status = normalize_status(row.get(STATUS))
        key = status if status else "(blank)"
        counts[key] = counts.get(key, 0) + 1
    mode = "DRY RUN, nothing is written" if summary.dry_run else "WRITE MODE"
    lines = [
        mode,
        "Header check: OK (all expected columns found)",
        f"Data rows read: {len(summary.table.rows)}",
        "Rows by Status: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())),
        f"Rows with Status new: {len(summary.actions)}",
    ]
    for item in summary.actions:
        session = clean_log_value(item.session) or "(blank Session)"
        detail = item.reason or "all checks passed"
        text = _ACTION_TEXT[item.action].format(status=item.status)
        lines.append(
            f"  row {item.row_number} | Session={session} | {item.outcome.value} | {detail} | {text}"
        )
    written = sum(summary.marked.values())
    lines.append(
        f"Written: {written}, skipped because the row changed: {summary.skipped_row_changed}"
        if not summary.dry_run
        else "Nothing was written."
    )
    return lines
