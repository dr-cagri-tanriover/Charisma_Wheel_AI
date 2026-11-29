"""Tests for row validation. Synthetic data only."""

import pytest
from fake_sheets import good_row

from charisma_wheel_ai.validation import (
    ATTRIBUTES,
    STATEMENT_COLUMNS,
    Outcome,
    SheetRow,
    classify_rows,
    find_duplicate_groups,
    is_valid_attribute_score,
    is_valid_email,
    is_valid_name,
    is_valid_session,
    is_valid_statement_score,
)


def rows_from(*dicts):
    return [SheetRow(number=i + 2, cells=d) for i, d in enumerate(dicts)]


def one(**overrides):
    results = classify_rows(rows_from(good_row(**overrides)))
    assert len(results) == 1
    return results[0]


# --- skipping and status text ------------------------------------------------


@pytest.mark.parametrize("status", ["new", " New ", "NEW", "nEw"])
def test_status_new_trimmed_and_case_insensitive(status):
    assert one(Status=status).outcome is Outcome.READY


@pytest.mark.parametrize(
    "status", ["", "   ", "emailed", "email_failed", "field_missing", "field_invalid",
               "duplicate_session", "offensive_ai_content", "newer", "anything"]
)
def test_other_statuses_skipped_even_if_row_is_bad(status):
    bad = good_row(Status=status, Email="not-an-email", Name="")
    assert classify_rows(rows_from(bad)) == []


# --- blank fields ------------------------------------------------------------


@pytest.mark.parametrize(
    "column",
    ["Session", "Name", "Email", "Strongest bank", "Growth edge", *ATTRIBUTES, *STATEMENT_COLUMNS],
)
def test_each_required_column_blank_gives_field_missing(column):
    result = one(**{column: ""})
    assert result.outcome is Outcome.FIELD_MISSING
    assert result.new_status == "field_missing"


def test_space_only_cell_counts_as_blank():
    assert one(Name="   ").outcome is Outcome.FIELD_MISSING


@pytest.mark.parametrize("column", ["Language", "Started", "Completed", "Source", "Added to GetResponse"])
def test_ignored_columns_may_be_blank_or_odd(column):
    assert one(**{column: ""}).outcome is Outcome.READY
    assert one(**{column: "anything \n goes"}).outcome is Outcome.READY


def test_missing_reason_names_columns_not_values():
    result = one(Name="", Email="  ")
    assert result.reason == "blank: Name, Email"


def test_statement_column_reason_is_short():
    column = STATEMENT_COLUMNS[4]
    result = one(**{column: ""})
    assert result.reason == "blank: Character statement_2"


# --- numbers -----------------------------------------------------------------


@pytest.mark.parametrize("text", ["0", "100", "72", "72.0", "13.1", "99.9", "007", " 55 ", "100.0"])
def test_valid_attribute_scores(text):
    assert is_valid_attribute_score(text.strip())
    assert one(Courage=text).outcome is Outcome.READY


@pytest.mark.parametrize(
    "text",
    ["101", "100.1", "-1", "-0", "abc", "72.50", "72.", ".5", "+72", "1e2", "NaN", "inf",
     "1,000", "72,5", "72 5", "7 2", "٣", "１２"],
)
def test_invalid_attribute_scores(text):
    assert not is_valid_attribute_score(text)
    assert one(Courage=text).outcome is Outcome.FIELD_INVALID


@pytest.mark.parametrize("text", ["1", "2", "3", "4", "5", " 4 "])
def test_valid_statement_scores(text):
    assert is_valid_statement_score(text.strip())
    assert one(**{STATEMENT_COLUMNS[0]: text}).outcome is Outcome.READY


@pytest.mark.parametrize("text", ["0", "6", "3.5", "3.0", "-1", "x", "1e0", "+3", "3,0", "٣"])
def test_invalid_statement_scores(text):
    assert not is_valid_statement_score(text)
    assert one(**{STATEMENT_COLUMNS[0]: text}).outcome is Outcome.FIELD_INVALID


# --- email -------------------------------------------------------------------


@pytest.mark.parametrize("text", ["a@b.co", "first.last@example.com", "x+tag@sub.example.org", "o'neil@example.com"])
def test_valid_emails(text):
    assert is_valid_email(text)


@pytest.mark.parametrize(
    "text",
    ["", "plain", "a@b", "a@@b.com", "a b@example.com", "a@exa mple.com", "a@example..com",
     ".a@example.com", "a.@example.com", "a..b@example.com", "a@-example.com", "a@example.c",
     "a@example.com, b@example.com", "a@example.com b@example.com", "<a@example.com>"],
)
def test_invalid_emails(text):
    assert not is_valid_email(text)
    assert one(Email=text or "x").outcome is Outcome.FIELD_INVALID


# --- Strongest bank, Growth edge --------------------------------------------


@pytest.mark.parametrize("text", ["Knowledge", "courage", " HUMOR ", "Vulnerability"])
def test_attribute_names_trimmed_and_case_insensitive(text):
    assert one(**{"Strongest bank": text, "Growth edge": text}).outcome is Outcome.READY


@pytest.mark.parametrize("text", ["Charisma", "Knowledge, Story", "Knowledge Story", "Humour"])
def test_attribute_names_must_be_exactly_one_of_six(text):
    assert one(**{"Strongest bank": text}).outcome is Outcome.FIELD_INVALID
    assert one(**{"Growth edge": text}).outcome is Outcome.FIELD_INVALID


def test_strongest_and_growth_need_not_match_scores():
    row = good_row(**{"Strongest bank": "Knowledge", "Growth edge": "Courage"})
    row["Courage"] = "99"
    row["Knowledge"] = "1"
    result = classify_rows(rows_from(row))[0]
    assert result.outcome is Outcome.READY
    assert result.valid.strongest_bank == "Knowledge"


# --- Session and Name --------------------------------------------------------


@pytest.mark.parametrize("text", ["abc123", "A-b_C", "9", " abc "])
def test_valid_sessions(text):
    assert is_valid_session(text.strip())
    assert one(Session=text).outcome is Outcome.READY


@pytest.mark.parametrize("text", ["ab c", "ab/c", "ab.c", "ab\\c", "é1", "a$", "../x"])
def test_invalid_sessions(text):
    assert not is_valid_session(text)
    assert one(Session=text).outcome is Outcome.FIELD_INVALID


def test_name_limits():
    assert is_valid_name("x" * 100)
    assert not is_valid_name("x" * 101)
    assert one(Name="x" * 100).outcome is Outcome.READY
    assert one(Name="x" * 101).outcome is Outcome.FIELD_INVALID


@pytest.mark.parametrize("text", ["Line\nBreak", "Line\rBreak", "Trailing\n", "a b", "a\x0bb"])
def test_name_line_breaks_invalid(text):
    assert not is_valid_name(text)
    assert one(Name=text).outcome is Outcome.FIELD_INVALID


def test_name_length_ignores_surrounding_spaces():
    assert one(Name="  " + "x" * 100 + "  ").outcome is Outcome.READY


# --- duplicates --------------------------------------------------------------


def test_two_new_rows_with_same_session_both_marked():
    results = classify_rows(rows_from(good_row(Session="dup1"), good_row(Session="dup1")))
    assert [r.outcome for r in results] == [Outcome.DUPLICATE_SESSION] * 2
    assert results[0].reason == "duplicate session, rows 2 and 3"
    assert results[1].reason == "duplicate session, rows 2 and 3"


def test_duplicate_comparison_trims_and_ignores_case():
    results = classify_rows(rows_from(good_row(Session="AbC1"), good_row(Session=" abc1 ")))
    assert [r.outcome for r in results] == [Outcome.DUPLICATE_SESSION] * 2


def test_new_row_matching_processed_row_is_marked_but_processed_row_untouched():
    rows = rows_from(good_row(Session="same", Status="emailed"), good_row(Session="same"))
    results = classify_rows(rows)
    assert len(results) == 1  # only the new row is returned and marked
    assert results[0].row_number == 3
    assert results[0].outcome is Outcome.DUPLICATE_SESSION
    assert "rows 2 and 3" in results[0].reason


def test_new_row_matching_row_with_blank_or_odd_status_is_marked():
    rows = rows_from(good_row(Session="same", Status=""), good_row(Session="same"))
    assert classify_rows(rows)[0].outcome is Outcome.DUPLICATE_SESSION


def test_three_rows_reason_lists_all_row_numbers():
    rows = rows_from(good_row(Session="x"), good_row(Session="x"), good_row(Session="x"))
    assert classify_rows(rows)[0].reason == "duplicate session, rows 2, 3 and 4"


def test_blank_session_is_never_a_duplicate():
    rows = rows_from(good_row(Session=""), good_row(Session="   "))
    results = classify_rows(rows)
    assert [r.outcome for r in results] == [Outcome.FIELD_MISSING] * 2
    assert find_duplicate_groups(rows) == {}


def test_distinct_sessions_are_not_duplicates():
    rows = rows_from(good_row(Session="a1"), good_row(Session="a2"))
    assert [r.outcome for r in classify_rows(rows)] == [Outcome.READY] * 2


# --- order of checks ---------------------------------------------------------


def test_missing_beats_duplicate_and_invalid():
    rows = rows_from(good_row(Session="d", Name=""), good_row(Session="d", Email="bad"))
    results = classify_rows(rows)
    assert results[0].outcome is Outcome.FIELD_MISSING
    # row 3 is invalid, but the duplicate check comes first
    assert results[1].outcome is Outcome.DUPLICATE_SESSION


def test_duplicate_beats_invalid():
    rows = rows_from(good_row(Session="d", Email="bad"), good_row(Session="d"))
    assert classify_rows(rows)[0].outcome is Outcome.DUPLICATE_SESSION


def test_missing_beats_invalid_in_same_row():
    result = one(Name="", Email="bad")
    assert result.outcome is Outcome.FIELD_MISSING


def test_invalid_reason_names_columns_not_values():
    result = one(Email="bad value", Courage="200")
    assert result.outcome is Outcome.FIELD_INVALID
    assert result.reason == "invalid: Email, Courage"
    assert "bad value" not in result.reason


# --- ready rows --------------------------------------------------------------


def test_ready_row_is_parsed():
    result = one(Name="  Test Person  ", Courage="72.5")
    assert result.outcome is Outcome.READY
    assert result.new_status is None
    assert result.valid.name == "Test Person"
    assert result.valid.attribute_scores["Courage"] == 72.5
    assert result.valid.statement_scores[STATEMENT_COLUMNS[0]] == 3
    assert len(result.valid.statement_scores) == 18


def test_rows_other_than_new_do_not_affect_ready_rows():
    rows = rows_from(good_row(Session="u1"), good_row(Session="u2", Status="emailed"))
    results = classify_rows(rows)
    assert [r.row_number for r in results] == [2]
