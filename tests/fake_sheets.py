"""A small in-memory fake of the Google Sheets API client (synthetic data only).

It supports exactly the calls the application makes:
spreadsheets().values().get / batchGet / update, each followed by .execute().
"""

from __future__ import annotations

import re

from charisma_wheel_ai.validation import (
    ATTRIBUTES,
    EXPECTED_HEADERS,
    STATEMENT_COLUMNS,
)

HEADER = list(EXPECTED_HEADERS)


def good_row(**overrides: str) -> dict[str, str]:
    """A valid synthetic row. Keyword names are column headers via overrides dict."""
    row = {
        "Status": "new",
        "Session": "sess-001",
        "Started": "2026-01-01 10:00",
        "Completed": "2026-01-01 10:05",
        "Language": "en",
        "Name": "Test Person",
        "Email": "test.person@example.com",
        "Strongest bank": "Courage",
        "Growth edge": "Humor",
        "Source": "web",
        "Added to GetResponse": "yes",
    }
    for i, attribute in enumerate(ATTRIBUTES):
        row[attribute] = str(50 + i * 5)
    for column in STATEMENT_COLUMNS:
        row[column] = "3"
    row.update(overrides)
    return row


def to_grid(rows: list[dict[str, str]], header: list[str] | None = None) -> list[list[str]]:
    header = header or HEADER
    return [list(header)] + [[r.get(h, "") for h in header] for r in rows]


def _col_index(letters: str) -> int:
    number = 0
    for ch in letters:
        number = number * 26 + (ord(ch) - ord("A") + 1)
    return number - 1


def _parse_cell(a1: str) -> tuple[int, int]:
    match = re.fullmatch(r".*!([A-Z]+)([0-9]+)", a1)
    assert match, a1
    return int(match.group(2)) - 1, _col_index(match.group(1))


class _Request:
    def __init__(self, fn):
        self._fn = fn

    def execute(self, num_retries: int = 0):
        return self._fn()


class FakeSheetsService:
    def __init__(self, grid: list[list[str]]):
        self.grid = grid
        self.calls: list[tuple[str, object]] = []
        self.writes: list[tuple[str, str]] = []
        self.fail_on: dict[str, Exception] = {}
        self.before_update = None  # callable(service, a1) run before a write

    # chain: service.spreadsheets().values()
    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, spreadsheetId, range, valueRenderOption=None):
        def run():
            self.calls.append(("get", range))
            self._maybe_fail("get")
            return {"values": [list(r) for r in self.grid]}

        return _Request(run)

    def batchGet(self, spreadsheetId, ranges, valueRenderOption=None):
        def run():
            self.calls.append(("batchGet", list(ranges)))
            self._maybe_fail("batchGet")
            return {
                "valueRanges": [
                    {"values": [[self._cell(a1)]]} if self._cell(a1) != "" else {}
                    for a1 in ranges
                ]
            }

        return _Request(run)

    def update(self, spreadsheetId, range, valueInputOption, body):
        def run():
            self.calls.append(("update", range))
            self._maybe_fail("update")
            if self.before_update:
                self.before_update(self, range)
            r, c = _parse_cell(range)
            while len(self.grid[r]) <= c:
                self.grid[r].append("")
            value = body["values"][0][0]
            self.grid[r][c] = value
            self.writes.append((range, value))
            return {"updatedCells": 1}

        return _Request(run)

    # helpers
    def _maybe_fail(self, name: str) -> None:
        if name in self.fail_on:
            raise self.fail_on[name]

    def _cell(self, a1: str) -> str:
        r, c = _parse_cell(a1)
        row = self.grid[r]
        return row[c] if c < len(row) else ""

    def status_of(self, sheet_row: int) -> str:
        return self.grid[sheet_row - 1][HEADER.index("Status")]
