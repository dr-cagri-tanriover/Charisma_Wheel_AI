# Charisma Wheel AI

A Python automation that reads Charisma Wheel survey rows from a Google Sheet, asks a local AI model (ollama) for a personalized feedback message, builds a PDF report with the Charisma Wheel chart, and emails it to the person.

## Docs

Project documentation lives in `docs/`. Start with `docs/README.md`.

## Commands

- `uv sync`: create or update `.venv` from `pyproject.toml` and `uv.lock`.
- `uv run pytest`: run the tests (`tests/`, with `src/` on the Python path).
- Live read-only check of the Google Sheet (run by Cagri in his own terminal, never by Claude). `--env-file` is required and must point outside the project folder (example only: `<secrets folder>/charisma_wheel_ai.env`):

```bash
uv run python scripts/live_read_check.py --env-file <path to env file>
```

Live run of the real row checks and Status writes, limited by scope (dry run unless `--yes-write`):

```bash
uv run python scripts/live_write_check.py --env-file <path to env file> --session TEST-<name>
```

- `uv add <package>` / `uv add --dev <package>` / `uv remove <package>`: change dependencies.
- `requirements.txt` is tracked in git and must be regenerated whenever a library is added or removed (permanent rule):

```bash
uv export --no-hashes --no-dev --no-emit-project -o requirements.txt
```

## Conventions

- Code lives in `src/charisma_wheel_ai/`. Tests live in `tests/`. Each feature is tested as it is built.
- Modules: `config.py` (settings), `logging_setup.py` (log file and per-user lines), `validation.py` (pure row rules, no network), `sheets.py` (Sheets client, safe Status write), `sheet_checks.py` (read, check, mark failing rows, return ready rows).
- `scripts/` holds owner-run live checks. Claude must never run them, because they read the real env file and key file. Both require `--env-file <path>` (no default). `scripts/live_read_check.py` runs the production `check_and_mark_rows` in dry-run mode over the whole sheet with a read-only Google scope and a client that has no update method. `scripts/live_write_check.py` runs the production `check_and_mark_rows` with a scope: `--session TEST-...`, `--rows N-M` (only rows whose Session starts with `TEST-` can be written) or `--all-rows` (whole sheet, like production). It is a dry run unless `--yes-write` is given. Duplicates are always detected across the whole sheet, and only in-scope rows are written. Both print Session IDs and failing column names only, and switch app logging off.
- `tests/fake_sheets.py` is an in-memory fake of the Sheets API used by the tests. It holds synthetic data only.
- SECRETS RULE (permanent): never put a `.env`, an env file, a Google key file or any other secret inside the project folder. Real secrets live in an external secrets folder outside the project. Claude must never list, open, read, stat or search that folder or any file in it, even to check that it exists, and must never run the live scripts. Only Cagri runs them.
- LIVE TESTS RULE (permanent, applies to every step): live scripts must call the same production entry points as the deployed app and may differ only by scope arguments (which rows or items are in scope) and a dry-run switch. Never separate logic, never hard-coded results. What Cagri sees in a live test must be what the deployed app would do, so he does not have to retest. Every new step that touches an outside system gets its live script built this way.
- Tests use synthetic data and mocks only. Never read a real env file. Never save sensitive data under `tests/` without Cagri's explicit approval (flag it first).
- No secrets or real personal data in any tracked file. `.env.example` holds fake placeholders only.
- Do not use em dashes in code, docs, comments or messages.
- Update this `CLAUDE.md` at the end of every build step.
- Work only in the local project folder. Never save project files in a cloud container.
- If unsure about something, ask Cagri instead of assuming.

## Git and data rules

### Git identity and operations

- Use only the global git `user.name` and `user.email` already configured on this machine (`dr-cagri-tanriover` with the GitHub noreply address). Never set or use any other name or email (no local config overrides, no `-c user.name=...` or `-c user.email=...`, no `--author` flags) without confirming with the user first.
- Never author or commit as "Claude". No `Co-Authored-By`, `Claude-Session` or other attribution trailers in commit messages.
- If the global identity is missing, stop and ask the user.
- Commits go straight to `main`. Do not create other branches.
- Show Cagri the commit message and wait for approval before committing. Do not add remotes or push unless the user asks, and never push without approval of the commit message.
- After each commit, check the identity with `git log -1 --format='%an <%ae> | %cn <%ce>'`. After the first push, verify on GitHub that the author shows as `dr-cagri-tanriover`.
- After editing files, verify the saved contents on disk.

### Project context

This is a Python project that generates feedback with local AI models to complement Charisma Wheel scores. The scores are computed from users' online survey answers.

### Data and model files are never committed

These rules mirror `.gitignore`. Survey data and local model files must stay out of git:

- Data: `data/`, `datasets/`, `*.csv`, `*.xlsx`, `*.parquet`, `*.sqlite`, `*.db`
- Model weights: `*.gguf`, `*.ggml`, `*.safetensors`, `*.bin`, `*.pt`, `*.pth`, `*.ckpt`, `*.onnx`, `models/`, `model_weights/`, `weights/`, `.cache/huggingface/`
- Environment files: `.env` and `.env.*` (only `.env.example` is tracked)
- Spec files: `prompts/` (untracked)
- Runtime outputs and credentials: see "Ignored runtime outputs" below

### Adding an exception

- Add a negation line to `.gitignore`, for example `!tests/fixtures/sample.csv`.
- A file cannot be re-included if one of its parent directories is ignored. In that case, change the directory rule from `dir/` to `dir/*` and add `!dir/` and the file's negation line.
- Only track small, synthetic, non-personal files this way.
- Confirm with the user before tracking any data file.

### Files that must stay tracked

`CLAUDE.md` and `docs/` are tracked and must not be ignored. `CLAUDE.md` is the source of truth for project rules. Do not ignore `*.lock` because `uv.lock` must be tracked.

## Python environment

- Python version: 3.12.
- The virtual environment lives at `.venv` in the project folder.
- Manage the virtual environment and packages with uv exclusively: `uv add`, `uv remove`, `uv sync`, `uv run`. Never use pip, `python -m venv`, conda, or poetry.
- Do not edit dependencies by hand outside uv commands. Only the `pyproject.toml` metadata (name, version, requires-python, pytest settings, and similar) may be edited directly.
- Commit `pyproject.toml`, `uv.lock`, `.python-version` and `requirements.txt`. Never commit `.venv`.

## App flow

1. A systemd timer starts the app every 5 minutes (oneshot service).
2. The app takes a local lock file so two runs never overlap.
3. It reads the Google Sheet and processes every row whose Status is `new`, one at a time.
4. Per row: validate fields (blank gives `field_missing`, invalid gives `field_invalid`, no email either way), build the Charisma Wheel chart and the `charisma_stats` / `charisma_survey` data, build the prompt, call ollama, run the sanity check, build the PDF, send the email, confirm it in the IMAP Sent folder, then write the Status.
5. A row ends as `emailed`, `email_failed`, `field_missing`, `field_invalid`, `duplicate_session` or `offensive_ai_content`.

## Spec files

The spec lives in `prompts/` (untracked, so it is not in git). If the project is rebuilt from scratch, ask Cagri for these files. Where `CLAUDE.md` decisions differ from a spec file, `CLAUDE.md` wins.

- `prompts/application_summary.md`: overall app description and example scenario (start here).
- `prompts/google_sheets_processing.md`: sheet columns, Status values, rules, `charisma_stats` and `charisma_survey`.
- `prompts/input_prompt_preparation.md`: how the ollama input prompt is built.
- `prompts/pdf_content.md`: PDF layout and text.
- `prompts/email_content.md`: email body and subject.

## Decisions

- Six attributes: Knowledge, Character, Story, Humor, Vulnerability, Courage. Courage is the master key.
- The `Language` column is ignored.
- Process all rows with Status `new`.
- A blank field sets Status to `field_missing`. An invalid entry sets Status to `field_invalid`. Either one stops that row and no email is sent.
- Row validation (spec rules 3 and 4 in `google_sheets_processing.md`, which apply only to rows with Status `new`). The columns `Language`, `Started`, `Completed`, `Source` and `Added to GetResponse` are never checked. Every other column must be non-blank: `Session`, `Name`, `Email`, `Strongest bank`, `Growth edge`, the six attribute scores and the 18 statement scores.
- Invalid means: an attribute score outside 0 to 100, a statement score outside 1 to 5 (the limits 0, 100, 1 and 5 are valid), a non-numeric score, or a malformed email address.
- A malformed email address is anything other than exactly one address of the shape `name@domain.tld` with no spaces.
- `Strongest bank` and `Growth edge` are not used in the PDF. The charisma stats come from the six scores.
- Number format (spec lines 35 and 37 of `google_sheets_processing.md` say whole or one-decimal numbers for attribute scores and whole numbers only for statement scores): after trimming spaces, a number cell must match digits only, or digits.digit (a dot and exactly one decimal digit). Anything else is invalid: `72.50`, `72.`, `.5`, `+72`, `1e2`, `NaN`, `1,000`, `72,5`. `72.0` is valid.
- Statement scores (1 to 5) must be whole numbers (digits only), so 3.5 is invalid. Attribute scores (0 to 100) may be whole or have one decimal.
- A cell with only spaces counts as blank.
- Duplicate sessions (spec rule 5, `google_sheets_processing.md` line 72): `Session` values are compared across all rows regardless of Status, after trimming spaces and ignoring case. If two or more rows have identical `Session` entries, only the rows whose Status is `new` are changed: they get Status `duplicate_session` and are not processed further. Rows with any other Status are never changed. A blank `Session` is never a duplicate (it is `field_missing`). Because only `new` rows change, a marked row is not re-checked on later runs.
- Order of checks for a row (spec rule 10, line 82): skip if Status is not `new`, then `field_missing`, then `duplicate_session`, then `field_invalid`, then process. The first check that fails decides the Status.
- `Strongest bank` and `Growth edge` (spec rule 6, line 74): must be non-blank and exactly one of the six attribute names, otherwise `field_invalid`. They need not match the highest or lowest scores.
- `Session` (spec rule 7, line 76): only letters, digits, `-` and `_` are allowed, otherwise `field_invalid`.
- `Name` (spec rule 8, line 78): no line breaks and at most 100 characters, otherwise `field_invalid`.
- Logging for `duplicate_session`: one line per affected row with `step=duplicate_check`, `result=failed`, and a reason that includes the sheet row numbers (approved: row numbers may appear in the reason).
- The `Status` value is trimmed and compared case-insensitively, so ` New ` and `NEW` count as `new` (spec rule 9, line 80). Any other Status, including a blank one, is skipped and left unchanged.
- Infrastructure failures (Sheets, ollama, SMTP unreachable and similar) leave the row as `new`, log the reason and stop the run.
- Status writes go by row number and write only the Status cell. Just before writing, the row's Status and Session cells are read again in one call. The write happens only if Status is still `new` and Session is unchanged, otherwise nothing is written (`skipped_row_changed`, logged as a warning) so an external edit is never overwritten. Re-read and write are back to back to keep the window short.
- Infrastructure errors (HTTP, auth, network, key file problems) become `SheetAccessError` with a short safe message (HTTP status, Google status, first reason and error type only; a separate `details` list adds Google's message with email addresses and long numbers replaced, plus a plain-language hint, for the live scripts), are logged at ERROR level, leave the row `new` and stop the run.
- A local lock file prevents overlapping runs.
- Google Sheets access uses `google-api-python-client` with a SERVICE ACCOUNT. `GOOGLE_CREDENTIALS_FILE` is the absolute path of its JSON key file, which must be outside the project folder. The sheet is shared with the service account's email address as an Editor. Only the scope `https://www.googleapis.com/auth/spreadsheets` is requested. The key file is never read by Claude, never inside the project, never committed, and never used in tests (tests use a fake Sheets service).
- The sheet is read with the formatted values (as displayed), so the number rules apply to the text shown in the cells. Row 1 is the header, columns are found by header name (any order), and a header is compared after trimming (a curly apostrophe counts as a straight one). Missing or repeated expected headers stop the run (`SheetStructureError`).
- `Session` allows ASCII letters and digits only (plus `-` and `_`). Numbers with leading zeros such as `007` count as whole numbers.
- Reasons in the log name column headers only (for example `invalid: Email, Courage` or `blank: Character statement_2`), never cell values.
- Log values from the sheet are made single-line (line breaks and control characters become spaces, 200 characters at most) so a cell can never add fake log lines.
- The AI model is `qwen3:8b` through the ollama Python client, with thinking disabled.
- Sanity check: a word list first, then an ollama judge.
- Offensive message: no PDF and no email. The message is saved under its Session ID in `offensive_ai_messages/` and Status becomes `offensive_ai_content`.
- No truncation of the message when it goes over 500 words.
- PDF: Letter size, Roboto font, chart embedded, a second page is allowed, a copy is kept in `pdf_output/`, the temporary chart file is deleted. Cagri picks the chart look from samples in step 7.
- Email: plain text, subject `Demet sent you a personalized Charisma Wheel!`, From name `Demet`.
- The IMAP Sent check waits at most 5 seconds, otherwise the row becomes `email_failed`.
- Deployment: systemd oneshot service plus a 5-minute timer.

## Build order

| Step | Work | Status |
| --- | --- | --- |
| 1 | Skeleton, config loader, logging, `CLAUDE.md` | Done |
| 2 | Sheet read, validation, safe Status write | Done |
| 3 | Lock file and run flow | Not started |
| 4 | Prompt builder | Not started |
| 5 | Ollama client | Not started |
| 6 | Sanity check | Not started |
| 7 | Chart samples (show Cagri first) | Not started |
| 8 | PDF | Not started |
| 9 | SMTP email | Not started |
| 10 | IMAP Sent check | Not started |
| 11 | End-to-end orchestration | Not started |
| 12 | systemd units | Not started |

## Configuration

Settings come from the real environment and, optionally, an env file whose path is passed in explicitly (`load_settings(env_file=...)`; the live scripts take `--env-file`, which is required; the systemd service uses `EnvironmentFile=` so the app sees plain environment variables and passes no file). There is no default `.env` lookup, no `CHARISMA_ENV_FILE` variable, and a given env file must exist. The live scripts use `load_sheet_settings`, which needs only `GOOGLE_SHEET_ID`, `GOOGLE_SHEET_TAB_NAME` and `GOOGLE_CREDENTIALS_FILE`. The env file is copied from the template `.env.example` to a folder OUTSIDE the project. The app refuses an env file inside the project folder (the tracked template `.env.example` is the only exception). `GOOGLE_CREDENTIALS_FILE` must be an absolute path (or start with `~`) outside the project folder, otherwise it is invalid. The other paths (logs, PDFs, lock file) are not secret and resolve against the project folder. Values are stripped and a blank value counts as missing. Booleans accept `1/true/yes/on` and `0/false/no/off` (any case). A bad config raises `ConfigError` naming variables only, never values.

Required: `GOOGLE_SHEET_ID`, `GOOGLE_SHEET_TAB_NAME`, `GOOGLE_CREDENTIALS_FILE`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_ADDRESS`, `IMAP_HOST`, `IMAP_PORT`, `IMAP_USERNAME`, `IMAP_PASSWORD`.

Defaults:

| Variable | Default |
| --- | --- |
| `SMTP_USE_SSL` | `true` (true = SSL on connect, false = STARTTLS) |
| `SMTP_FROM_NAME` | `Demet` |
| `IMAP_USE_SSL` | `true` |
| `IMAP_SENT_FOLDER` | `Sent` |
| `IMAP_SENT_WAIT_SECONDS` | `5` (must not be negative) |
| `OLLAMA_HOST` | `http://localhost:11434` |
| `OLLAMA_MODEL` | `qwen3:8b` |
| `LOG_DIR` | `logs` |
| `PDF_OUTPUT_DIR` | `pdf_output` |
| `OFFENSIVE_MESSAGES_DIR` | `offensive_ai_messages` |
| `LOCK_FILE` | `charisma_wheel_ai.lock` |

If real secrets are ever needed to continue (Google credentials, SMTP or IMAP passwords), flag it to Cagri. Do not read any env file, key file or credential store, and do not touch the secrets folder.

## Logging rules

- The log file is `logs/log_record.md` (`LOG_DIR`), one Markdown list line per event: `- <time> | <LEVEL> | <message>`.
- Per-user lines use `log_user_step` and look like `Session=<id> | Name=<name> | Email=<email> | step=<step> | result=<result>[ | reason=<reason>]`.
- Only the `UserRef` fields (Session, Name, Email) may appear per user. Steps not tied to one user (for example reading the sheet) use `log_run_event`: `step=<step> | result=<result>[ | reason=<reason>]`.
- Levels: INFO for ok steps, WARNING for a row that failed a check or was skipped, ERROR for infrastructure failures.
- Never log scores, message text, credentials or tokens. Reasons are short and generic.

## Ignored runtime outputs

Not tracked in git: `logs/`, `pdf_output/`, `offensive_ai_messages/`, `charisma_wheel_ai.lock`, `credentials*.json`, `client_secret*.json`, `service_account*.json`, `token.json`, `prompts/`, `.env`. These ignore rules are only a safety net: secrets must not be in the project folder at all.

## Open questions

- Assumed, not written in the spec (low risk, will be applied unless Cagri objects): attribute names in `Strongest bank` and `Growth edge` are compared after trimming and ignoring case; `Session` is trimmed and compared ignoring case for duplicates (this was approved in the thread); a blank `Session` is excluded from the duplicate check; `Session` is trimmed before the rule 7 character check; a number is valid only as digits or digits.digit after trimming (so `72.0` is valid and `72.50` is not); a malformed email is anything other than one `name@domain.tld` address with no spaces (approved in the thread).
- Confirm the real Hostinger Sent folder name in step 10. The spec also mentions "Gonderildi".

## License

Proprietary, all rights reserved. See LICENSE.md.
