"""Tests for the sheet client using a fake Sheets service (no network, no credentials)."""

import pytest
from fake_sheets import HEADER, FakeSheetsService, good_row, to_grid

from charisma_wheel_ai.sheets import (
    SCOPES,
    SheetAccessError,
    SheetClient,
    SheetStructureError,
    WriteResult,
    column_letter,
)


def make(rows, **kwargs):
    service = FakeSheetsService(to_grid(rows, **kwargs))
    return service, SheetClient(service, "sheet-id", "Sheet 1")


def test_scope_is_sheets_only():
    assert SCOPES == ("https://www.googleapis.com/auth/spreadsheets",)


@pytest.mark.parametrize("index,letters", [(0, "A"), (25, "Z"), (26, "AA"), (27, "AB"), (51, "AZ"), (52, "BA"), (701, "ZZ"), (702, "AAA")])
def test_column_letter(index, letters):
    assert column_letter(index) == letters


def test_read_table_maps_headers_and_row_numbers():
    _, client = make([good_row(Session="a1"), good_row(Session="a2")])
    table = client.read_table()
    assert [r.number for r in table.rows] == [2, 3]
    assert table.rows[1].get("Session") == "a2"
    assert "Status" in table.header


def test_short_rows_are_padded_with_blanks():
    service = FakeSheetsService(to_grid([good_row()]))
    service.grid[1] = service.grid[1][:7]  # trailing cells missing, as Sheets does
    table = SheetClient(service, "id", "T").read_table()
    assert table.rows[0].get("Courage") == ""
    assert table.rows[0].get("Name") == "Test Person"


def test_column_order_does_not_matter():
    header = list(reversed(HEADER))
    _, client = make([good_row()], header=header)
    table = client.read_table()
    assert table.rows[0].get("Name") == "Test Person"


def test_curly_apostrophe_in_header_is_accepted():
    header = [h.replace("don't", "don’t") for h in HEADER]
    _, client = make([good_row()], header=header)
    assert client.read_table().rows[0].get("Status") == "new"


def test_missing_header_raises_structure_error_naming_columns_only():
    header = [h for h in HEADER if h != "Email"]
    _, client = make([good_row()], header=header)
    with pytest.raises(SheetStructureError) as exc:
        client.read_table()
    assert "Email" in str(exc.value)
    assert "test.person@example.com" not in str(exc.value)


def test_repeated_header_raises_structure_error():
    _, client = make([good_row()], header=HEADER + ["Name"])
    with pytest.raises(SheetStructureError):
        client.read_table()


def test_empty_sheet_raises_structure_error():
    service = FakeSheetsService([])
    with pytest.raises(SheetStructureError):
        SheetClient(service, "id", "T").read_table()


def test_read_failure_becomes_sheet_access_error_without_details():
    service, client = make([good_row()])
    service.fail_on["get"] = ConnectionError("secret-ish detail token=abc")
    with pytest.raises(SheetAccessError) as exc:
        client.read_table()
    assert "ConnectionError" in str(exc.value)
    assert "token" not in str(exc.value)


def test_http_error_reports_status_code_only():
    class FakeResp:
        status = 403

    class FakeHttpError(Exception):
        resp = FakeResp()

    service, client = make([good_row()])
    service.fail_on["get"] = FakeHttpError("body with private details")
    with pytest.raises(SheetAccessError) as exc:
        client.read_table()
    assert str(exc.value) == "Google API error (HTTP 403)"


def test_tab_name_with_quote_is_escaped():
    service = FakeSheetsService(to_grid([good_row()]))
    SheetClient(service, "id", "Bob's tab").read_table()
    assert service.calls[0] == ("get", "'Bob''s tab'")


# --- safe writes -------------------------------------------------------------


def test_write_status_writes_only_the_status_cell():
    service, client = make([good_row(Session="a1"), good_row(Session="a2")])
    table = client.read_table()
    before = [list(r) for r in service.grid]
    result = client.write_status(table, 3, "a2", "field_invalid")
    assert result is WriteResult.WRITTEN
    assert service.writes == [("'Sheet 1'!A3", "field_invalid")]
    after = service.grid
    changed = [(r, c) for r in range(len(after)) for c in range(len(after[r])) if after[r][c] != before[r][c]]
    assert changed == [(2, 0)]


def test_status_column_found_by_header_not_position():
    header = list(reversed(HEADER))
    service, client = make([good_row()], header=header)
    table = client.read_table()
    client.write_status(table, 2, "sess-001", "duplicate_session")
    letter = column_letter(header.index("Status"))
    assert service.writes == [(f"'Sheet 1'!{letter}2", "duplicate_session")]


def test_write_is_skipped_if_status_changed_by_someone_else():
    service, client = make([good_row()])
    table = client.read_table()
    service.grid[1][0] = "emailed"  # external edit after the read
    assert client.write_status(table, 2, "sess-001", "field_missing") is WriteResult.SKIPPED_ROW_CHANGED
    assert service.writes == []
    assert service.status_of(2) == "emailed"


def test_new_with_other_case_still_counts_as_new():
    service, client = make([good_row(Status=" NEW ")])
    table = client.read_table()
    assert client.write_status(table, 2, "sess-001", "field_missing") is WriteResult.WRITTEN


def test_write_is_skipped_if_session_changed():
    service, client = make([good_row(Session="a1")])
    table = client.read_table()
    service.grid[1][HEADER.index("Session")] = "someone-else"
    assert client.write_status(table, 2, "a1", "field_invalid") is WriteResult.SKIPPED_ROW_CHANGED
    assert service.writes == []


def test_write_is_skipped_if_rows_shifted_by_insert():
    service, client = make([good_row(Session="a1")])
    table = client.read_table()
    service.grid.insert(1, [""] * len(HEADER))  # a row inserted above, so row 2 is now blank
    assert client.write_status(table, 2, "a1", "field_invalid") is WriteResult.SKIPPED_ROW_CHANGED
    assert service.writes == []


def test_reread_and_write_happen_back_to_back():
    service, client = make([good_row()])
    table = client.read_table()
    service.calls.clear()
    client.write_status(table, 2, "sess-001", "field_missing")
    assert [name for name, _ in service.calls] == ["batchGet", "update"]


def test_only_known_statuses_can_be_written():
    _, client = make([good_row()])
    table = client.read_table()
    with pytest.raises(ValueError):
        client.write_status(table, 2, "sess-001", "new")
    with pytest.raises(ValueError):
        client.write_status(table, 2, "sess-001", "anything")


def test_write_failure_becomes_sheet_access_error():
    service, client = make([good_row()])
    table = client.read_table()
    service.fail_on["update"] = TimeoutError("slow")
    with pytest.raises(SheetAccessError):
        client.write_status(table, 2, "sess-001", "field_missing")
    assert service.status_of(2) == "new"


def test_reread_failure_means_no_write():
    service, client = make([good_row()])
    table = client.read_table()
    service.fail_on["batchGet"] = ConnectionError("down")
    with pytest.raises(SheetAccessError):
        client.write_status(table, 2, "sess-001", "field_missing")
    assert service.writes == []


def test_build_service_with_missing_key_file_shows_the_path_only(tmp_path):
    from charisma_wheel_ai.config import SheetSettings
    from charisma_wheel_ai.sheets import build_sheets_service

    missing = tmp_path / "no-such-key.json"  # never a real credential file
    with pytest.raises(SheetAccessError) as exc:
        build_sheets_service(SheetSettings("id", "Tab", missing))
    assert str(exc.value) == (
        f"The key file path in GOOGLE_CREDENTIALS_FILE does not exist: {missing}"
    )


def test_build_service_with_directory_instead_of_file(tmp_path):
    from charisma_wheel_ai.config import SheetSettings
    from charisma_wheel_ai.sheets import build_sheets_service

    with pytest.raises(SheetAccessError) as exc:
        build_sheets_service(SheetSettings("id", "Tab", tmp_path))
    assert "is not a file" in str(exc.value)


# --- detailed, sanitized Google errors ---------------------------------------

import json  # noqa: E402


class _Resp:
    def __init__(self, status):
        self.status = status


class FakeHttpError(Exception):
    """Stands in for googleapiclient.errors.HttpError (synthetic content)."""

    def __init__(self, status, body):
        super().__init__("raw text that must never be shown: SECRET-RAW")
        self.resp = _Resp(status)
        self.content = body if isinstance(body, bytes) else json.dumps(body).encode()


def fail_with(error):
    service = FakeSheetsService(to_grid([good_row()]))
    service.fail_on["get"] = error
    with pytest.raises(SheetAccessError) as exc:
        SheetClient(service, "id", "T").read_table()
    return exc.value


SERVICE_DISABLED = {
    "error": {
        "code": 403,
        "status": "PERMISSION_DENIED",
        "message": "Google Sheets API has not been used in project 123456789012 before or it is disabled. "
        "Contact robot-1@my-project.iam.gserviceaccount.com for help.",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": "SERVICE_DISABLED",
                "metadata": {"consumer": "projects/123456789012", "secretish": "SECRET-META"},
            }
        ],
        "extra": "SECRET-EXTRA",
    }
}


def test_service_disabled_gives_status_reason_message_and_hint():
    error = fail_with(FakeHttpError(403, SERVICE_DISABLED))
    assert str(error) == "Google API error (HTTP 403, PERMISSION_DENIED, reason=SERVICE_DISABLED)"
    lines = error.details
    assert lines[0] == "HTTP status: 403"
    assert lines[1] == "Google status: PERMISSION_DENIED"
    assert lines[2] == "Reason: SERVICE_DISABLED"
    assert lines[3].startswith("Message: Google Sheets API has not been used in project <number>")
    assert "<email>" in lines[3]
    assert "not enabled" in lines[4] and "Hint" in lines[4]


def test_nothing_secret_leaks_from_the_error_body():
    error = fail_with(FakeHttpError(403, SERVICE_DISABLED))
    text = str(error) + "\n".join(error.details)
    for leaked in ("123456789012", "robot-1", "SECRET-META", "SECRET-EXTRA", "SECRET-RAW", "consumer"):
        assert leaked not in text


def test_permission_denied_hint_is_about_sharing_the_sheet():
    body = {"error": {"code": 403, "status": "PERMISSION_DENIED",
                      "message": "The caller does not have permission",
                      "errors": [{"reason": "forbidden", "domain": "global"}]}}
    error = fail_with(FakeHttpError(403, body))
    assert "reason=forbidden" in str(error)
    hint = error.details[-1]
    assert "not shared" in hint and "client_email" in hint and "Workspace" in hint


def test_access_not_configured_reason_means_api_not_enabled():
    body = {"error": {"code": 403, "message": "Access Not Configured.",
                      "errors": [{"reason": "accessNotConfigured"}]}}
    assert "not enabled" in fail_with(FakeHttpError(403, body)).details[-1]


@pytest.mark.parametrize(
    "status,word",
    [(404, "spreadsheet ID"), (400, "tab name"), (401, "key file was rejected"), (429, "Too many")],
)
def test_other_statuses_get_a_hint(status, word):
    error = fail_with(FakeHttpError(status, {"error": {"code": status, "message": "x"}}))
    assert word in error.details[-1]


def test_non_json_body_falls_back_to_status_only():
    error = fail_with(FakeHttpError(403, b"<html>secret page</html>"))
    assert str(error) == "Google API error (HTTP 403)"
    assert "secret page" not in "\n".join(error.details)


def test_long_digits_emails_and_tokens_are_replaced_and_message_is_short():
    from charisma_wheel_ai.sheets import _safe_text

    text = _safe_text("project 1234567 mail a.b@c.example.com token " + "A" * 45 + " " + "w " * 400)
    assert "1234567" not in text and "a.b@c" not in text and "A" * 45 not in text
    assert "<number>" in text and "<email>" in text and "<redacted>" in text
    assert len(text) <= 303


def test_error_lines_summary_first_then_details():
    from charisma_wheel_ai.sheets import error_lines

    error = fail_with(FakeHttpError(403, SERVICE_DISABLED))
    lines = error_lines(error)
    assert lines[0].startswith("FAILED: Google API error (HTTP 403")
    assert lines[1:] == error.details


def test_auth_refresh_error_gets_a_hint_without_details_from_the_exception():
    class RefreshError(Exception):
        pass

    error = fail_with(RefreshError("invalid_grant: SECRET-TOKEN"))
    assert str(error) == "RefreshError"
    assert "SECRET-TOKEN" not in "\n".join(error.details)
    assert "clock" in error.details[-1]
