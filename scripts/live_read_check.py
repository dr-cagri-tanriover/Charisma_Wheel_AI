"""Live READ-ONLY check of the Google Sheet connection and the row rules.

Run by the project owner on their own machine, with their own env file and
service account key file, both kept OUTSIDE the project folder.

It runs the SAME production code path as the deployed app (check_and_mark_rows)
in dry-run mode over the whole sheet, so the results match what the real app
would decide. It prints a safe summary only: counts, the header check, and for
each "new" row the Session ID, the outcome and the NAMES of the failing columns.
It never prints names, emails, scores or any other cell value.

Read-only guarantees:
- the Google client is created with the read-only scope, so Google refuses writes;
- the client is wrapped so it has no update method at all;
- dry-run mode never calls the write function;
- app logging is switched off so no names or emails reach the screen or a file.

Usage (the env file path is required; there is no default):
    uv run python scripts/live_read_check.py --env-file <path to your env file>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from charisma_wheel_ai.config import ConfigError, load_sheet_settings  # noqa: E402
from charisma_wheel_ai.logging_setup import disable_logging  # noqa: E402
from charisma_wheel_ai.sheet_checks import check_and_mark_rows, summary_lines  # noqa: E402
from charisma_wheel_ai.sheets import (  # noqa: E402
    READONLY_SCOPES,
    SheetClient,
    SheetError,
    build_sheets_service,
    error_lines,
)


class _ReadOnlyValues:
    def __init__(self, values):
        self._values = values

    def get(self, **kwargs):
        return self._values.get(**kwargs)

    def batchGet(self, **kwargs):  # noqa: N802 - Google API name
        return self._values.batchGet(**kwargs)


class _ReadOnlySpreadsheets:
    def __init__(self, spreadsheets):
        self._spreadsheets = spreadsheets

    def values(self):
        return _ReadOnlyValues(self._spreadsheets.values())


class ReadOnlyService:
    """Wraps a Sheets service and exposes only get and batchGet."""

    def __init__(self, service):
        self._service = service

    def spreadsheets(self):
        return _ReadOnlySpreadsheets(self._service.spreadsheets())


def summarize(client: SheetClient) -> list[str]:
    """Run the production checks in dry-run mode and return safe summary lines."""
    return summary_lines(check_and_mark_rows(client, scope=None, dry_run=True))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Live read-only check of the Google Sheet (writes nothing)"
    )
    parser.add_argument(
        "--env-file",
        required=True,
        help="path to your env file, kept outside the project folder "
        "(for example <secrets folder>/charisma_wheel_ai.env)",
    )
    args = parser.parse_args()
    disable_logging()
    try:
        # environ={} means only the env file is used, not the shell environment.
        sheet = load_sheet_settings(env_file=args.env_file, environ={})
    except ConfigError as exc:
        print(f"{exc}")
        print("Fix what is named above in your env file or the --env-file path and run again.")
        return 2

    try:
        service = build_sheets_service(sheet, scopes=READONLY_SCOPES)
        client = SheetClient(ReadOnlyService(service), sheet.sheet_id, sheet.tab_name)
        for line in summarize(client):
            print(line)
    except SheetError as exc:
        for line in error_lines(exc):
            print(line)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
