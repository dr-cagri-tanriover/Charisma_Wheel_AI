"""Live check that runs the REAL production row checks and Status writes.

Run by the project owner on their own machine, with an env file kept OUTSIDE the
project folder (--env-file is required).

This calls the same entry point as the deployed app (check_and_mark_rows). The
only differences from production are the scope arguments and the dry-run switch.
There is no separate logic and no hard-coded result: the Status written is
whatever the real rules decide (field_missing, duplicate_session, field_invalid,
or nothing for a ready row).

Scope (you must choose one):
  --session TEST-XYZ   only the row(s) with exactly that Session (must start with TEST-)
  --rows 7 or 5-9      only those sheet rows; only rows whose Session starts with TEST- are written
  --all-rows           the whole sheet, exactly like production (use with care)
The checks always look at the whole sheet, so duplicates are found exactly as in
production. Only rows inside the scope are ever written.

Mode: dry run by default (writes nothing). Add --yes-write to really write.

Usage:
    uv run python scripts/live_write_check.py --env-file <path> --session TEST-DELETE-ME-001
    uv run python scripts/live_write_check.py --env-file <path> --rows 5-9 --yes-write
    uv run python scripts/live_write_check.py --env-file <path> --all-rows
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from charisma_wheel_ai.config import ConfigError, load_sheet_settings  # noqa: E402
from charisma_wheel_ai.logging_setup import disable_logging  # noqa: E402
from charisma_wheel_ai.sheet_checks import (  # noqa: E402
    RowScope,
    check_and_mark_rows,
    make_test_scope,
    summary_lines,
)
from charisma_wheel_ai.sheets import (  # noqa: E402
    SheetClient,
    SheetError,
    build_sheets_service,
    error_lines,
)


def build_scope(
    session: str | None, rows: str | None, all_rows: bool
) -> RowScope | None:
    """Scope from the command line. None means the whole sheet (--all-rows only)."""
    if all_rows:
        if session is not None or rows is not None:
            raise ValueError("--all-rows cannot be combined with --session or --rows")
        return None
    return make_test_scope(session=session, rows=rows)


def run(client: SheetClient, scope: RowScope | None, write: bool) -> list[str]:
    """Run the production checks (dry run unless write) and return safe summary lines."""
    return summary_lines(check_and_mark_rows(client, scope=scope, dry_run=not write))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Live run of the real row checks and Status writes, limited by scope"
    )
    parser.add_argument(
        "--env-file",
        required=True,
        help="path to your env file, kept outside the project folder",
    )
    parser.add_argument("--session", help="only the row(s) with this Session (must start with TEST-)")
    parser.add_argument("--rows", help="only these sheet rows, for example 7 or 5-9 (Session must start with TEST-)")
    parser.add_argument("--all-rows", action="store_true", help="the whole sheet, like production")
    parser.add_argument(
        "--yes-write", action="store_true", help="really write (otherwise dry run)"
    )
    args = parser.parse_args()
    try:
        scope = build_scope(args.session, args.rows, args.all_rows)
    except ValueError as exc:
        parser.error(str(exc))
    disable_logging()
    try:
        # environ={} means only the env file is used, not the shell environment.
        sheet = load_sheet_settings(env_file=args.env_file, environ={})
    except ConfigError as exc:
        print(f"{exc}")
        print("Fix what is named above in your env file or the --env-file path and run again.")
        return 2
    try:
        service = build_sheets_service(sheet)
        client = SheetClient(service, sheet.sheet_id, sheet.tab_name)
        for line in run(client, scope, args.yes_write):
            print(line)
    except SheetError as exc:
        for line in error_lines(exc):
            print(line)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
