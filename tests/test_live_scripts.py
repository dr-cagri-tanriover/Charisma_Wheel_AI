"""Tests for the owner-run live check scripts, using the fake Sheets service only."""

import importlib.util
from pathlib import Path

import pytest
from fake_sheets import FakeSheetsService, good_row, to_grid

from charisma_wheel_ai.logging_setup import get_logger
from charisma_wheel_ai.sheet_checks import check_and_mark_rows, make_test_scope
from charisma_wheel_ai.sheets import SheetClient

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


read_check = load("live_read_check")
write_check = load("live_write_check")


@pytest.fixture(autouse=True)
def _reset_logger():
    yield
    logger = get_logger()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.propagate = True


def make(rows):
    return FakeSheetsService(to_grid(rows))


# --- read check --------------------------------------------------------------


def test_read_check_prints_safe_summary_and_writes_nothing():
    rows = [
        good_row(Session="ok1", Name="Alice Secret", Email="alice.secret@example.com", Courage="77"),
        good_row(Session="bad1", Name="Bob Secret", Email="bob-bad", Courage="55"),
        good_row(Session="gone", Name="", Status="new"),
        good_row(Session="old1", Status="emailed"),
    ]
    service = make(rows)
    client = SheetClient(read_check.ReadOnlyService(service), "id", "Tab")
    text = "\n".join(read_check.summarize(client))
    assert service.writes == []
    assert "DRY RUN" in text
    assert "Data rows read: 4" in text
    assert "Rows with Status new: 3" in text
    assert "Session=ok1 | ready | all checks passed | ready, nothing to write" in text
    assert "Session=bad1 | field_invalid | invalid: Email | would write field_invalid (dry run)" in text
    assert "Session=gone | field_missing | blank: Name | would write field_missing (dry run)" in text
    for secret in ("Alice", "Secret", "alice.secret", "bob-bad", "77", "55"):
        assert secret not in text


def test_read_check_uses_the_production_entry_point_not_its_own_rules():
    source = (SCRIPTS / "live_read_check.py").read_text(encoding="utf-8")
    assert "check_and_mark_rows" in source
    for forbidden in ("classify_rows", "write_status", ".update(", "field_invalid", "field_missing"):
        assert forbidden not in source.split('"""', 2)[2], forbidden


def test_read_only_wrapper_has_no_update():
    wrapped = read_check.ReadOnlyService(make([good_row()]))
    with pytest.raises(AttributeError):
        wrapped.spreadsheets().values().update(
            spreadsheetId="x", range="A1", valueInputOption="RAW", body={}
        )


# --- write check: same decisions as production ------------------------------


def test_write_check_source_has_no_hard_coded_results():
    source = (SCRIPTS / "live_write_check.py").read_text(encoding="utf-8")
    body = source.split('"""', 2)[2]
    assert "check_and_mark_rows" in body
    for forbidden in ("field_invalid", "field_missing", "duplicate_session", "classify_rows", ".write_status("):
        assert forbidden not in body, forbidden


def test_real_write_of_a_blank_name_gives_field_missing():
    """The case from the first live test: a blank Name must give field_missing."""
    service = make([good_row(Session="TEST-ONE", Name="")])
    scope = write_check.build_scope("TEST-ONE", None, False)
    lines = write_check.run(SheetClient(service, "id", "Tab"), scope, write=True)
    assert service.status_of(2) == "field_missing"
    assert any("wrote field_missing" in line for line in lines)


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"Name": ""}, "field_missing"),
        ({"Email": "bad"}, "field_invalid"),
        ({"Courage": "101"}, "field_invalid"),
        ({"Name": "", "Email": "bad"}, "field_missing"),
    ],
)
def test_script_writes_exactly_what_production_would_write(overrides, expected):
    row = good_row(Session="TEST-ONE", **overrides)
    live, prod = make([row]), make([row])
    write_check.run(SheetClient(live, "id", "Tab"), write_check.build_scope("TEST-ONE", None, False), write=True)
    check_and_mark_rows(SheetClient(prod, "id", "Tab"))
    assert live.status_of(2) == prod.status_of(2) == expected


def test_ready_row_is_not_written_and_dry_run_is_the_default_behavior():
    service = make([good_row(Session="TEST-OK")])
    lines = write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope("TEST-OK", None, False), write=False)
    assert service.writes == []
    assert any("ready, nothing to write" in line for line in lines)


def test_dry_run_shows_what_would_be_written_and_writes_nothing():
    service = make([good_row(Session="TEST-ONE", Name="")])
    lines = write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope("TEST-ONE", None, False), write=False)
    assert service.writes == []
    assert service.status_of(2) == "new"
    assert any("would write field_missing (dry run)" in line for line in lines)
    assert "DRY RUN, nothing is written" in lines[0]


def test_scoped_write_touches_only_in_scope_rows():
    rows = [
        good_row(Session="real-1", Name=""),         # row 2: failing but not a test row
        good_row(Session="TEST-A", Name=""),         # row 3: in scope
        good_row(Session="TEST-B", Email="bad"),     # row 4: test row, but outside the scope
    ]
    service = make(rows)
    lines = write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope("TEST-A", None, False), write=True)
    assert service.writes == [("'Tab'!A3", "field_missing")]
    assert service.status_of(2) == "new" and service.status_of(4) == "new"
    text = "\n".join(lines)
    assert "Session=real-1 | field_missing | blank: Name | out of scope, not written" in text
    assert "Session=TEST-B | field_invalid | invalid: Email | out of scope, not written" in text


def test_rows_scope_never_writes_non_test_rows():
    rows = [good_row(Session="real-1", Name=""), good_row(Session="TEST-A", Name="")]
    service = make(rows)
    write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope(None, "2-3", False), write=True)
    assert service.writes == [("'Tab'!A3", "field_missing")]
    assert service.status_of(2) == "new"


def test_out_of_scope_duplicates_are_still_detected():
    rows = [
        good_row(Session="TEST-D", Status="emailed"),  # row 2: processed row, outside scope
        good_row(Session="TEST-D"),                    # row 3: in scope, duplicates row 2
        good_row(Session="test-d"),                    # row 4: same session, outside scope (lowercase prefix)
    ]
    service = make(rows)
    write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope("TEST-D", None, False), write=True)
    assert service.writes == [("'Tab'!A3", "duplicate_session")]
    assert service.status_of(2) == "emailed"
    assert service.status_of(4) == "new"


def test_all_rows_scope_is_the_whole_sheet_like_production():
    rows = [good_row(Session="real-1", Name=""), good_row(Session="TEST-A", Email="bad")]
    live, prod = make(rows), make(rows)
    assert write_check.build_scope(None, None, True) is None
    write_check.run(SheetClient(live, "id", "Tab"), None, write=True)
    check_and_mark_rows(SheetClient(prod, "id", "Tab"))
    assert live.grid == prod.grid
    assert live.status_of(2) == "field_missing" and live.status_of(3) == "field_invalid"


def test_scope_building_rules():
    with pytest.raises(ValueError):
        write_check.build_scope(None, None, False)            # no scope and no --all-rows
    with pytest.raises(ValueError):
        write_check.build_scope("real-1", None, False)        # not a TEST- session
    with pytest.raises(ValueError):
        write_check.build_scope("TEST-A", None, True)         # --all-rows combined with a scope
    with pytest.raises(ValueError):
        write_check.build_scope(None, "1-3", False)           # row 1 is the header
    with pytest.raises(ValueError):
        write_check.build_scope(None, "9-5", False)
    with pytest.raises(ValueError):
        write_check.build_scope(None, "abc", False)


def test_output_has_no_names_emails_or_scores_and_no_log_leaks(capsys):
    rows = [good_row(Session="TEST-A", Name="Alice Secret", Email="alice@example.com", Courage="77", **{"Strongest bank": "nope"})]
    service = make(rows)
    from charisma_wheel_ai.logging_setup import disable_logging

    disable_logging()
    lines = write_check.run(SheetClient(service, "id", "Tab"), write_check.build_scope("TEST-A", None, False), write=True)
    captured = capsys.readouterr()
    text = "\n".join(lines) + captured.out + captured.err
    assert captured.err == ""
    for secret in ("Alice", "Secret", "alice@example.com", "77"):
        assert secret not in text
    assert "invalid: Strongest bank" in text


# --- arguments ----------------------------------------------------------------


@pytest.mark.parametrize("module,argv", [
    (read_check, ["script"]),
    (write_check, ["script", "--session", "TEST-ONE"]),
])
def test_env_file_argument_is_required(module, argv, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2
    assert "--env-file" in capsys.readouterr().err


@pytest.mark.parametrize("extra", [
    [],                                       # no scope at all
    ["--session", "real-1"],                  # not a TEST- session
    ["--all-rows", "--session", "TEST-A"],    # conflicting scope
    ["--rows", "1-3"],                        # includes the header row
])
def test_write_check_refuses_bad_scope_before_touching_any_file(extra, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["script", "--env-file", "/nonexistent/never-opened.env", *extra])
    with pytest.raises(SystemExit) as exc:
        write_check.main()
    assert exc.value.code == 2
    assert "never-opened" not in capsys.readouterr().out


def test_env_file_inside_project_is_refused_by_the_scripts(monkeypatch, capsys):
    from charisma_wheel_ai.config import PROJECT_ROOT

    monkeypatch.setattr("sys.argv", ["script", "--env-file", str(PROJECT_ROOT / "x.env")])
    assert read_check.main() == 2
    assert "outside the project folder" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["script", "--env-file", str(PROJECT_ROOT / "x.env"), "--all-rows"])
    assert write_check.main() == 2


def test_make_test_scope_requires_test_prefix():
    assert make_test_scope(session="TEST-A").session_prefix == "TEST-"
    with pytest.raises(ValueError):
        make_test_scope(session="A")
