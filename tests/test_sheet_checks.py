"""End-to-end tests of check_and_mark_rows with a fake Sheets service."""

import logging

import pytest
from fake_sheets import HEADER, FakeSheetsService, good_row, to_grid

from charisma_wheel_ai.logging_setup import LOG_FILE_NAME, get_logger, setup_logging
from charisma_wheel_ai.sheet_checks import check_and_mark_rows
from charisma_wheel_ai.sheets import SheetAccessError, SheetClient, SheetStructureError


@pytest.fixture(autouse=True)
def log_dir(tmp_path):
    setup_logging(tmp_path)
    yield tmp_path
    logger = get_logger()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def make(rows):
    service = FakeSheetsService(to_grid(rows))
    return service, SheetClient(service, "sheet-id", "Sheet1")


def log_lines(log_dir):
    return (log_dir / LOG_FILE_NAME).read_text(encoding="utf-8").splitlines()


def test_good_rows_are_returned_and_nothing_is_written():
    service, client = make([good_row(Session="a1"), good_row(Session="a2")])
    summary = check_and_mark_rows(client)
    assert [r.session for r in summary.ready] == ["a1", "a2"]
    assert service.writes == []
    assert summary.marked == {}


def test_failing_rows_are_marked_with_the_right_status():
    rows = [
        good_row(Session="ok1"),
        good_row(Session="m1", Name=""),
        good_row(Session="d1"),
        good_row(Session="d1"),
        good_row(Session="i1", Email="bad"),
    ]
    service, client = make(rows)
    summary = check_and_mark_rows(client)
    assert [r.session for r in summary.ready] == ["ok1"]
    assert service.status_of(2) == "new"
    assert service.status_of(3) == "field_missing"
    assert service.status_of(4) == "duplicate_session"
    assert service.status_of(5) == "duplicate_session"
    assert service.status_of(6) == "field_invalid"
    assert summary.marked == {"field_missing": 1, "duplicate_session": 2, "field_invalid": 1}


def test_only_new_rows_are_changed_even_when_they_share_a_session_with_processed_rows():
    rows = [
        good_row(Session="p1", Status="emailed"),
        good_row(Session="p1"),
        good_row(Session="x", Status="field_invalid", Email="bad"),
        good_row(Session="y", Status=""),
    ]
    service, client = make(rows)
    check_and_mark_rows(client)
    assert service.status_of(2) == "emailed"
    assert service.status_of(3) == "duplicate_session"
    assert service.status_of(4) == "field_invalid"
    assert service.status_of(5) == ""
    assert [w[0] for w in service.writes] == ["'Sheet1'!A3"]


def test_marked_rows_are_not_checked_again_on_the_next_run():
    service, client = make([good_row(Session="d"), good_row(Session="d")])
    check_and_mark_rows(client)
    writes_after_first = len(service.writes)
    summary = check_and_mark_rows(client)
    assert len(service.writes) == writes_after_first
    assert summary.ready == []


def test_external_edit_between_read_and_write_is_not_overwritten(log_dir):
    service, client = make([good_row(Name="")])

    original = client.read_table

    def read_then_edit():
        table = original()
        service.grid[1][0] = "emailed"  # someone edits right after our read
        return table

    client.read_table = read_then_edit
    summary = check_and_mark_rows(client)
    assert service.writes == []
    assert service.status_of(2) == "emailed"
    assert summary.skipped_row_changed == 1
    assert any("result=skipped" in line for line in log_lines(log_dir))


def test_read_failure_is_logged_and_stops_the_run(log_dir):
    service, client = make([good_row()])
    service.fail_on["get"] = ConnectionError("down")
    with pytest.raises(SheetAccessError):
        check_and_mark_rows(client)
    lines = log_lines(log_dir)
    assert len(lines) == 1
    assert "ERROR" in lines[0] and "step=read_sheet | result=failed" in lines[0]


def test_write_failure_leaves_row_new_logs_and_stops_the_run(log_dir):
    rows = [good_row(Session="m1", Name=""), good_row(Session="m2", Name="")]
    service, client = make(rows)
    service.fail_on["update"] = TimeoutError("slow")
    with pytest.raises(SheetAccessError):
        check_and_mark_rows(client)
    assert service.status_of(2) == "new"
    assert service.status_of(3) == "new"  # run stopped, second row not touched
    assert len([c for c in service.calls if c[0] == "update"]) == 1
    assert any("ERROR" in l and "step=write_status | result=failed" in l for l in log_lines(log_dir))


def test_structure_error_stops_the_run_before_any_write(log_dir):
    header = [h for h in HEADER if h != "Session"]
    service = FakeSheetsService(to_grid([good_row()], header=header))
    with pytest.raises(SheetStructureError):
        check_and_mark_rows(SheetClient(service, "id", "T"))
    assert service.writes == []


def test_log_lines_use_only_allowed_fields_and_row_numbers_for_duplicates(log_dir):
    rows = [good_row(Session="dup", Name="Ann", Email="ann@example.com"),
            good_row(Session="dup", Name="Bob", Email="bob@example.com")]
    _, client = make(rows)
    check_and_mark_rows(client)
    text = "\n".join(log_lines(log_dir))
    assert "Session=dup | Name=Ann | Email=ann@example.com | step=duplicate_check | result=failed | reason=row 2, duplicate session, rows 2 and 3" in text
    assert "Session=dup | Name=Bob | Email=bob@example.com | step=duplicate_check | result=failed" in text
    assert "step=write_status | result=ok" in text


def test_logs_never_contain_scores_or_statement_text(log_dir):
    rows = [good_row(Session="s1", Courage="200"), good_row(Session="s2")]
    _, client = make(rows)
    check_and_mark_rows(client)
    text = "\n".join(log_lines(log_dir))
    assert "200" not in text
    assert "Before I speak" not in text
    assert "reason=row 2, invalid: Courage" in text


def test_name_with_line_break_cannot_create_extra_log_lines(log_dir):
    rows = [good_row(Session="s1", Name="Eve\n- fake | INFO | injected line")]
    _, client = make(rows)
    check_and_mark_rows(client)
    lines = log_lines(log_dir)
    assert all(l.startswith("- ") for l in lines)
    assert not any(l.startswith("- fake") for l in lines)


def test_levels_used(log_dir):
    rows = [good_row(Session="ok"), good_row(Session="bad", Email="x")]
    _, client = make(rows)
    check_and_mark_rows(client)
    lines = log_lines(log_dir)
    assert any("| WARNING |" in l and "step=check_field_values" in l for l in lines)
    assert any("| INFO |" in l and "step=validate_row" in l for l in lines)
    assert not any("| ERROR |" in l for l in lines)


def test_blank_name_on_a_test_row_is_field_missing_not_field_invalid():
    """Regression check for the live test: a blank Name must give field_missing."""
    service, client = make([good_row(Session="TEST-DELETE-ME-001", Name="")])
    check_and_mark_rows(client)
    assert service.status_of(2) == "field_missing"
    assert [w[1] for w in service.writes] == ["field_missing"]


def test_blank_name_with_an_invalid_email_is_still_field_missing():
    service, client = make([good_row(Session="TEST-X", Name="", Email="bad")])
    check_and_mark_rows(client)
    assert service.status_of(2) == "field_missing"


# --- scope and dry run (shared by production and the live scripts) -----------


def test_dry_run_decides_the_same_as_a_real_run_but_writes_nothing():
    rows = [good_row(Session="m", Name=""), good_row(Session="d"), good_row(Session="d"),
            good_row(Session="i", Email="bad"), good_row(Session="ok")]
    dry_service, dry_client = make(rows)
    real_service, real_client = make(rows)
    dry = check_and_mark_rows(dry_client, dry_run=True)
    real = check_and_mark_rows(real_client)
    assert dry_service.writes == []
    assert [(a.row_number, a.status) for a in dry.actions] == [(a.row_number, a.status) for a in real.actions]
    assert [r.session for r in dry.ready] == [r.session for r in real.ready] == ["ok"]


def test_scope_limits_writes_but_not_duplicate_detection():
    from charisma_wheel_ai.sheet_checks import RowScope

    rows = [good_row(Session="TEST-X", Status="emailed"), good_row(Session="TEST-X"), good_row(Session="other", Name="")]
    service, client = make(rows)
    summary = check_and_mark_rows(client, scope=RowScope(session_prefix="TEST-"))
    assert service.status_of(3) == "duplicate_session"
    assert service.status_of(2) == "emailed"
    assert service.status_of(4) == "new"
    assert [a.action.value for a in summary.actions] == ["written", "out_of_scope"]


def test_parse_row_range():
    from charisma_wheel_ai.sheet_checks import parse_row_range

    assert parse_row_range("7") == (7, 7)
    assert parse_row_range(" 5 - 9 ") == (5, 9)
    for bad in ("", "1", "0-3", "9-5", "a-b", "3-"):
        with pytest.raises(ValueError):
            parse_row_range(bad)
