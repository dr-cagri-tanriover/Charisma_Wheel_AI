"""Tests for config loading. All values are synthetic; no real .env is read."""

from pathlib import Path

import pytest

from charisma_wheel_ai.config import PROJECT_ROOT, ConfigError, load_settings

NO_FILE = Path("does-not-exist.env")

REQUIRED = {
    "GOOGLE_SHEET_ID": "sheet-123",
    "GOOGLE_SHEET_TAB_NAME": "Responses",
    "GOOGLE_CREDENTIALS_FILE": "creds/fake.json",
    "SMTP_HOST": "smtp.example.com",
    "SMTP_PORT": "465",
    "SMTP_USERNAME": "sender@example.com",
    "SMTP_PASSWORD": "fake-smtp-secret",
    "SMTP_FROM_ADDRESS": "sender@example.com",
    "IMAP_HOST": "imap.example.com",
    "IMAP_PORT": "993",
    "IMAP_USERNAME": "sender@example.com",
    "IMAP_PASSWORD": "fake-imap-secret",
}


def load(environ, base_dir=Path("/base")):
    return load_settings(env_file=NO_FILE, environ=environ, base_dir=base_dir)


def test_defaults_applied():
    s = load(REQUIRED)
    assert s.smtp.use_ssl is True
    assert s.smtp.from_name == "Demet"
    assert s.imap.use_ssl is True
    assert s.imap.sent_folder == "Sent"
    assert s.imap.sent_wait_seconds == 5.0
    assert s.ollama.host == "http://localhost:11434"
    assert s.ollama.model == "qwen3:8b"
    assert s.smtp.port == 465
    assert s.imap.port == 993


def test_relative_paths_resolve_against_base_dir_and_absolute_kept():
    env = {**REQUIRED, "PDF_OUTPUT_DIR": "/abs/pdfs"}
    s = load(env, base_dir=Path("/base"))
    assert s.paths.log_dir == Path("/base/logs")
    assert s.paths.offensive_messages_dir == Path("/base/offensive_ai_messages")
    assert s.paths.lock_file == Path("/base/charisma_wheel_ai.lock")
    assert s.sheet.credentials_file == Path("/base/creds/fake.json")
    assert s.paths.pdf_output_dir == Path("/abs/pdfs")


def test_default_base_dir_is_project_root():
    s = load_settings(env_file=NO_FILE, environ=REQUIRED)
    assert s.paths.log_dir == PROJECT_ROOT / "logs"


def test_missing_variables_reported_by_name_only():
    env = {k: v for k, v in REQUIRED.items() if k not in ("SMTP_PASSWORD", "GOOGLE_SHEET_ID")}
    with pytest.raises(ConfigError) as exc:
        load(env)
    message = str(exc.value)
    assert message == "Configuration error (missing: GOOGLE_SHEET_ID, SMTP_PASSWORD)"
    for value in REQUIRED.values():
        assert value not in message


def test_nothing_set_lists_all_required_names():
    with pytest.raises(ConfigError) as exc:
        load({})
    assert exc.value.missing == sorted(REQUIRED)
    assert exc.value.invalid == []


def test_blank_value_counts_as_missing():
    env = {**REQUIRED, "SMTP_HOST": "   ", "IMAP_HOST": ""}
    with pytest.raises(ConfigError) as exc:
        load(env)
    assert exc.value.missing == ["IMAP_HOST", "SMTP_HOST"]


def test_invalid_values_reported_with_missing_in_one_message():
    env = {
        **REQUIRED,
        "SMTP_PORT": "abc",
        "IMAP_USE_SSL": "maybe",
        "IMAP_SENT_WAIT_SECONDS": "-1",
    }
    del env["SMTP_USERNAME"]
    with pytest.raises(ConfigError) as exc:
        load(env)
    assert str(exc.value) == (
        "Configuration error (missing: SMTP_USERNAME; "
        "invalid: IMAP_SENT_WAIT_SECONDS, IMAP_USE_SSL, SMTP_PORT)"
    )
    assert "maybe" not in str(exc.value)


@pytest.mark.parametrize("text", ["1", "true", "YES", "On", " True "])
def test_bool_true_forms(text):
    assert load({**REQUIRED, "SMTP_USE_SSL": text}).smtp.use_ssl is True


@pytest.mark.parametrize("text", ["0", "false", "NO", "Off"])
def test_bool_false_forms_and_float_seconds(text):
    env = {
        **REQUIRED,
        "SMTP_USE_SSL": text,
        "IMAP_USE_SSL": text,
        "IMAP_SENT_WAIT_SECONDS": "2.5",
    }
    s = load(env)
    assert s.smtp.use_ssl is False
    assert s.imap.use_ssl is False
    assert s.imap.sent_wait_seconds == 2.5


def test_passwords_absent_from_repr():
    s = load(REQUIRED)
    text = repr(s)
    assert "fake-smtp-secret" not in text
    assert "fake-imap-secret" not in text


def test_env_file_read_and_environ_overrides(tmp_path):
    env_file = tmp_path / ".env"
    lines = [f"{k}={v}" for k, v in REQUIRED.items()]
    lines.append("OLLAMA_MODEL=file-model")
    lines.append("SMTP_FROM_NAME=File Name")
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    s = load_settings(
        env_file=env_file,
        environ={"OLLAMA_MODEL": "env-model"},
        base_dir=tmp_path,
    )
    assert s.ollama.model == "env-model"
    assert s.smtp.from_name == "File Name"
    assert s.sheet.sheet_id == "sheet-123"


def test_env_example_loads_cleanly():
    example = PROJECT_ROOT / ".env.example"
    s = load_settings(env_file=example, environ={})
    assert s.smtp.host == "smtp.example.com"
    assert s.smtp.port == 465
    assert s.imap.port == 993
    assert s.ollama.model == "qwen3:8b"
