"""Tests for logging setup. Synthetic users only."""

import dataclasses
import logging
import re

import pytest

from charisma_wheel_ai.logging_setup import (
    LOG_FILE_NAME,
    UserRef,
    get_logger,
    log_user_step,
    setup_logging,
)

USER = UserRef(session_id="abc123", name="Test Person", email="test@example.com")
LINE = (
    r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \| %s \| "
    r"Session=abc123 \| Name=Test Person \| Email=test@example\.com \| "
    r"step=%s \| result=%s%s$"
)


@pytest.fixture(autouse=True)
def _clean_logger():
    yield
    logger = get_logger()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def read_lines(log_dir):
    text = (log_dir / LOG_FILE_NAME).read_text(encoding="utf-8")
    return text.splitlines()


def test_log_line_exact_format(tmp_path):
    log_dir = tmp_path / "logs"
    setup_logging(log_dir)
    log_user_step(USER, "read_row", "ok")
    lines = read_lines(log_dir)
    assert len(lines) == 1
    assert re.match(LINE % ("INFO", "read_row", "ok", ""), lines[0])


def test_log_line_with_reason_and_error_level(tmp_path):
    setup_logging(tmp_path)
    log_user_step(USER, "send_email", "failed", reason="smtp unavailable", level=logging.ERROR)
    lines = read_lines(tmp_path)
    assert re.match(
        LINE % ("ERROR", "send_email", "failed", r" \| reason=smtp unavailable"),
        lines[0],
    )


def test_setup_logging_twice_leaves_one_handler_and_one_line(tmp_path):
    setup_logging(tmp_path)
    setup_logging(tmp_path)
    assert len(get_logger().handlers) == 1
    assert get_logger().propagate is False
    log_user_step(USER, "read_row", "ok")
    assert len(read_lines(tmp_path)) == 1


def test_user_ref_fields_exactly_session_name_email():
    assert [f.name for f in dataclasses.fields(UserRef)] == ["session_id", "name", "email"]


def test_values_are_kept_to_one_line_and_shortened(tmp_path):
    setup_logging(tmp_path)
    nasty = UserRef(session_id="s1", name="Eve\n- fake | INFO | x", email="e@example.com")
    log_user_step(nasty, "check", "failed", reason="line1\nline2")
    log_user_step(UserRef("s2", "x" * 500, "e@example.com"), "check", "ok")
    lines = read_lines(tmp_path)
    assert len(lines) == 2
    assert "Name=Eve - fake | INFO | x" in lines[0]
    assert "reason=line1 line2" in lines[0]
    assert "x" * 201 not in lines[1] and "..." in lines[1]


def test_log_run_event_format(tmp_path):
    from charisma_wheel_ai.logging_setup import log_run_event

    setup_logging(tmp_path)
    log_run_event("read_sheet", "failed", reason="Network error", level=logging.ERROR)
    lines = read_lines(tmp_path)
    assert re.match(
        r"^- \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \| ERROR \| step=read_sheet \| result=failed \| reason=Network error$",
        lines[0],
    )


def test_disable_logging_sends_lines_nowhere(tmp_path, capsys):
    from charisma_wheel_ai.logging_setup import disable_logging

    setup_logging(tmp_path)
    disable_logging()
    log_user_step(USER, "read_row", "ok")
    log_user_step(USER, "send_email", "failed", level=logging.ERROR)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert (tmp_path / LOG_FILE_NAME).read_text(encoding="utf-8") == ""
    assert get_logger().propagate is False
