# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

- Added a `--quiet` global flag that keeps stderr clean by silencing the
  `[askgo]` log lines, so a piped run (e.g. `askgo ask "..." --quiet |
  jq`) has nothing on stderr while the JSON result still goes to stdout.
  The flag is checked in the single `_log` choke point, so every
  subcommand's log line is covered. Covered by a new `TestQuiet` suite in
  `tests/test_cli.py`.
- Added an `--output FILE` global flag that tees the result JSON to a file
  as well as stdout, so a run can be logged without a shell redirect. The
  parent directories are created, and a bad or unwritable path is reported
  on stderr without failing the run, so the "always print one JSON object on
  stdout" contract still holds. It is handy when logging a batch of runs.
  Covered by a new `TestOutput` suite in `tests/test_cli.py`.
- Added a `config` subcommand that prints the resolved settings as JSON
  without launching a browser, mirroring `status` and `auth`. It dumps every
  setting `from_env` and the CLI overrides settled on -- the base URL, model,
  headless flag, timeouts, the state/auth/media/debug paths, the CDP endpoint,
  and the rest -- so env and override issues can be checked at a glance. The
  settings ride along under `debug["settings"]`, and the four paths are
  normalized to POSIX strings so the output is stable across platforms. Covered
  by a new browser-free `TestConfig` suite in `tests/test_cli.py`.

## [0.3.0] - 2026-12-12

- Added a short, honest 30-day retrospective in `docs/30-day-retrospective.md`
  covering what was built across the two repos, where the work got stuck, and
  what's next.
- Added an `auth` subcommand that reports whether a saved login session exists
  without launching a browser: it mirrors `login`'s check -- a JWT token in the
  auth-state file (longer than 50 chars) or a non-trivial Playwright
  storage_state file -- and prints the usual JSON object with the details in
  `debug`. It is handy in a shell script or cron job that wants to know whether
  a session is on hand before it dispatches an `ask`. Covered by a new
  browser-free `TestAuth` suite in `tests/test_cli.py`.

- Added the ability to read the `ask` prompt from stdin: omit the prompt
  (or pass `-`) and `askgo ask` reads it from the pipe, so
  `echo "..." | askgo ask` and `askgo ask -` both work. An empty prompt is
  reported as a clear error instead of being sent to the browser. Covered by a
  new parser test and a browser-free `TestAskStdin` suite in `tests/test_cli.py`.

- Added `--json` as an alias for the `--compact` flag, so a run can be
  collapsed to a single-line JSON object with either spelling. The output
  stays one parseable JSON object either way; the alias is handy when piping
  into `jq` (e.g. `askgo ask "..." --json | jq -r .reply`). Covered by a new
  parser test in `tests/test_cli.py`.

- Added a `status` subcommand that reports whether a `serve` browser is running without launching one: it reads the pidfile, checks the pid is still alive, and does a single quick probe of the CDP endpoint, then prints the usual JSON object (the details ride along in `debug`). It is handy in a shell script or cron job that wants to know whether the multi-turn browser is up before it dispatches an `ask`. Covered by three new browser-free tests in `tests/test_cli.py`.

- Fixed `probe --headed`: the flag was parsed but ignored, so `askgo probe --headed` still ran the browser headless. `cmd_probe` now forces a visible browser like `ask --headed` does, which is what you want while tuning selectors. Covered by two new browser-free tests in `tests/test_cli.py`.

- Added `tests/test_media.py`, a browser-free suite for the media-extraction module, which had no coverage. It uses tiny fakes for the Playwright page/context (the same pattern as `tests/test_ipc.py`) to lock in how a URL's extension decides the media kind -- query strings stripped, matching case-insensitive, unknown extensions defaulting to `image` -- and the module's headline contract that a single failed download is recorded with `ok=false` and a reason instead of blocking the rest. It also covers the `data:`-URL skip, the `--no-save-media` path, and the fall-back to the whole page when the reply carries no media.

- Made `stop` idempotent: a stale pidfile (left behind when a `serve` was
  killed, crashed, or lost to a reboot) used to make `stop` fail with
  "could not stop serve: [Errno 3] No such process". It now clears the stale
  pidfile and reports success, so `stop` is safe to run again. Covered by new
  tests in `tests/test_cli.py`.
- Added a `--compact` global flag that prints the result as a single-line JSON
  object instead of the default indented form, which is friendlier when piping
  or teeing a run into a log file. The output stays one parseable JSON object
  either way; covered by a new test in `tests/test_cli.py`.
- Made the `serve` reachability probe retry a few times instead of giving up on
  a single miss: a `serve` browser takes a moment to launch Chromium and open
  its CDP port, so an `ask` fired right after `serve &` could probe once, miss
  it, and silently fall back to a fresh ephemeral browser (losing the multi-turn
  conversation). It now retries with a short backoff, with a regression test in
  `tests/test_cli.py`.
- Added a `--version` flag that prints the version as a single JSON object on
  stdout (honoring the "always print one JSON object" contract) instead of
  argparse's plain-text version line, and fixed the stale `__version__` in
  `askgo/__init__.py` (it read 0.1.0 while the package and last release are
  0.2.0) so the flag reports the real version.
- Synced the README env-var table and the `config.py` docstring with the two
  variables `Config.from_env` reads but neither listed: `ASKGO_AUTH_STATE_FILE`
  (where the auth state is saved) and `ASKGO_LOGIN_TIMEOUT_S` (seconds to wait
  for a first-time login). Closes the same gap the `.env.example` sync left in
  the table.
- Synced `.env.example` with the variables `Config.from_env` actually reads:
  added `ASKGO_LOGIN_TIMEOUT_S` (integer seconds for a first-time login) and
  `ASKGO_AUTH_STATE_FILE`, and noted that the two numeric vars are plain
  integers.
- Made `Config.from_env` tolerate a malformed numeric `.env` value: a typo like
  `ASKGO_TIMEOUT_MS=60s` or an empty value used to raise a bare `int()` traceback
  that skipped the "always print one JSON object on stdout" contract (config is
  built before the CLI's error handler). It now falls back to the default and
  warns on stderr instead, with a regression test in `tests/test_config.py`.
- Fixed a stale reference in the README: the Development section still said CI
  runs on Python 3.9 and 3.12, but the matrix moved to 3.11 and 3.12 when 3.9
  was dropped.
- Made the Playwright import in `askgo/selectors.py` type-only so the hand-tuned
  selector patterns can be imported and tested without a browser, and added
  `tests/test_selectors.py` to lock those patterns in (login / logout markers,
  the model picker, the composer, and the send / stop / new-chat buttons, in
  both Chinese and English).
- Dropped Python 3.9 from the CI test matrix: it reached end-of-life in October
  2025 and the runner image no longer ships it, so the 3.9 leg could not even
  start. The matrix now runs on 3.11 and 3.12.
- Added a test suite for the IPC file-queue layer (`tests/test_ipc.py`) covering the
  path helpers, the timeout-and-cleanup path, and `process_request`'s success /
  empty-reply / new-session / model-fallback / unexpected-error branches.
- Added a "How it works" diagram to the README.

## [0.2.0] - 2026-11-12

### Added
- A unit test suite in `tests/` covering config, error mapping, and the CLI
  argument parsing (18 tests, run with `python -m unittest discover -s tests`).
- A CI matrix that runs on both Python 3.9 and 3.12, plus a ruff lint job.
- `requirements-dev.txt` for the test/lint tooling.
- A rendered terminal screenshot in the README.
- A `CONTRIBUTING.md`, a `SECURITY.md`, and an issue-template config so new
  issues come in through the right template.

### Changed
- Tidied imports and a few small cleanups flagged by ruff.
- Refreshed the README's Development section with test and lint commands.

## [0.1.0] - 2026-11-11

### Added
- The `ask` command: send a prompt and get the reply back as JSON.
- The `login` command for a one-time interactive login that saves the session.
- The `serve` / `stop` pair for a long-lived browser so multi-turn chats carry on.
- The `probe` command to dump candidate selectors to `debug/` for tuning.
- Media handling: images / video / audio are downloaded to `media/` by default,
  or returned as links with `--no-save-media`.
- A basic CI workflow that byte-compiles the package and checks imports.
- The MIT license and a `.gitignore` that keeps login state and secrets out.

### Changed
- Wrote the README and all docs in English.
