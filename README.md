# AskGo CLI

A small command-line client that drives the [askgo.co](https://askgo.co) web UI
with [Playwright](https://playwright.dev/python/). I built it because AskGo only
has a web interface and no public API, so a terminal agent (like Codex CLI) can
send prompts and get structured JSON back instead of me clicking around.

[![CI](https://github.com/pakewnn-cpu/askgo-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/pakewnn-cpu/askgo-cli/actions/workflows/ci.yml)

![A sample askgo-cli run](docs/demo.png)

## How it works

```
you or an agent
      │  a prompt
      ▼
   askgo-cli  ──Playwright──▶  askgo.co web UI
      │
      ▼
  one JSON object on stdout
  (reply text, and/or media links or local files)
```

`ask` reuses a long-lived `serve` browser when one is reachable on the CDP
endpoint, so a conversation carries on; otherwise it launches a fresh headless
browser for that single call. The login state is saved once and reused, so you
are not prompted to sign in again.

## Install

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt      # or: pip install playwright
python -m playwright install chromium # one-time: downloads the browser
cp .env.example .env                 # then edit .env
```

The `playwright install chromium` step only needs to run once per machine.

## First-time login (once)

```bash
python -m askgo.cli login
```

A visible browser opens; log in by hand. The session is saved to
`.askgo/storage_state.json` and reused on every later run. If it expires, re-run
`login` — a run that can't authenticate returns exit code **2** with a screenshot.

## Usage

```bash
# one-shot: fresh headless browser, uses the saved login state
python -m askgo.cli ask "explain closures" --model <model-name>

# read the prompt from stdin instead of the command line
echo "explain closures" | python -m askgo.cli ask
cat error.log | python -m askgo.cli ask -   # `-` means "take the prompt from stdin"

# media only, don't download the files
python -m askgo.cli ask "draw a cat" --no-save-media

# multi-turn: keep a browser alive and reuse the conversation
python -m askgo.cli serve &            # in one terminal
python -m askgo.cli ask "what was my last question?"   # continues the chat
python -m askgo.cli ask "and now..." --new-session      # start a fresh chat
python -m askgo.cli stop               # stop the serve browser
python -m askgo.cli status             # is the serve browser running?
python -m askgo.cli auth             # is a saved login session present? (no browser)
python -m askgo.cli config           # dump the resolved settings as JSON (no browser)
python -m askgo.cli --version          # print the version as JSON, like every run
python -m askgo.cli ask "list 3 fruits" --json | jq -r .reply   # single-line JSON into jq
python -m askgo.cli ask "list 3 fruits" --output run.json        # also tee the JSON to a file
python -m askgo.cli ask "list 3 fruits" --quiet | jq -r .reply    # clean stderr for a pipe
```

`ask` decides for itself: if a `serve` browser is reachable on the CDP endpoint
(default `http://127.0.0.1:9222`), the call is routed through it so the
conversation carries on. If nothing is running, it spins up a fresh headless
browser for that single call and exits. `--serve` forces the IPC path, and
`--new-session` starts a clean conversation even when a `serve` is up.

## Commands

Global flags (any subcommand): `--base-url URL`, `--state-file PATH`,
`--timeout MS`, `--compact` (alias `--json`), `--output FILE`, `--quiet`.

| command | what it does | flags |
|---------|--------------|-------|
| `ask "prompt"` | send a prompt, print the reply as JSON; omit the prompt (or pass `-`) to read it from stdin | `--model`, `--no-save-media`, `--new-session`, `--serve`, `--headed` |
| `login` | interactive first-time login, saves the session | — |
| `serve` | start a long-lived browser for multi-turn `ask` | `--serve-timeout N` (auto-stop after N s, 0 = until Ctrl-C) |
| `stop` | stop a running `serve`; idempotent — a stale pidfile is just cleared | — |
| `status` | report whether a `serve` is running (pidfile + CDP probe); no browser | — |
| `auth` | report whether a saved login session exists; no browser | — |
| `config` | print the resolved settings as JSON; no browser | — |
| `probe` | dump candidate selectors to `debug/` for tuning | `--headed` |

## Output

Every run prints **one JSON object to stdout**; all logs and warnings go to
stderr so the JSON stays parseable.

By default the object is indented for reading. Pass `--compact` (or its
alias `--json`) to print it as a single line, which is friendlier when
piping or teeing a run into a log file -- or piping straight into `jq`.
Add `--output FILE` to write the same object to a file as well as stdout
(a tee), which is handy when logging a batch of runs; the parent
directories are created, and a bad or unwritable path is reported on
stderr without failing the run. Pass `--quiet` to keep stderr clean: the
`[askgo]` log lines (a "serve running on ..." notice, a "result written
to ..." tee notice, and the like) are skipped, so a piped run has nothing
on stderr. The JSON result still goes to stdout, so the "one JSON object
on stdout" contract is unchanged -- handy when you pipe a run into `jq`
and don't want the log chatter mixed in.

```json
{
  "ok": true,
  "model": "gpt-x",
  "reply": "...",
  "media": [{"type": "image", "url": "...", "path": "media/image_....png", "ok": true}],
  "session_id": null,
  "error": null,
  "debug": {}
}
```

- A text reply fills `reply`; `media` is an empty list.
- A media-only reply (image / video / audio) leaves `reply` as `null` and puts
  the result under `media[]`. By default each file is downloaded into `./media`
  and the local `path` is returned; with `--no-save-media` only the `url` is
  returned. One failed download doesn't fail the whole run — that item's `ok` is
  `false` and the text result is still returned.
- On failure, `ok` is `false`, `error` says what happened, and `debug` names the
  failed step/selector plus a screenshot path under `./debug`.

## Exit codes

| code | meaning |
|------|---------|
| 0    | success |
| 1    | client / generation error (selector missing, timeout, empty reply) |
| 2    | not logged in / login expired |

## Config

Everything is read from `.env` and can be overridden on the command line; nothing
is hardcoded.

| variable | default | what it does |
|----------|---------|--------------|
| `ASKGO_BASE_URL` | `https://askgo.co` | site base URL |
| `ASKGO_DEFAULT_MODEL` | *(empty)* | model used when `--model` is omitted |
| `ASKGO_HEADLESS` | `1` | `0` keeps the browser visible |
| `ASKGO_TIMEOUT_MS` | `60000` | per-step timeout |
| `ASKGO_STATE_FILE` | `.askgo/storage_state.json` | saved login state |
| `ASKGO_AUTH_STATE_FILE` | `.askgo/auth_state.json` | where the auth state is saved |
| `ASKGO_MEDIA_DIR` | `media` | where media is saved |
| `ASKGO_DEBUG_DIR` | `debug` | where screenshots go |
| `ASKGO_SERVE_URL` | `http://127.0.0.1:9222` | CDP endpoint for `serve` |
| `ASKGO_USER_AGENT` | *(empty)* | optional user-agent override |
| `ASKGO_LOGIN_TIMEOUT_S` | `600` | seconds to wait for a first-time login |

## Selectors

All page selectors live in `askgo/selectors.py`. They're best-effort (role / aria
/ placeholder based) and need tuning against the real page. Run
`python -m askgo.cli probe` to dump candidate elements to `debug/`.

## Development

The project is laid out so it is easy to hack on:

```bash
pip install -r requirements-dev.txt   # playwright + pytest + ruff
python -m playwright install chromium  # one-time browser download
```

Run the test suite:

```bash
python -m unittest discover -s tests
```

Lint with ruff (the same checks CI runs):

```bash
ruff check askgo tests
```

`python -m compileall -q askgo tests` byte-compiles everything and catches
syntax errors early. All of these run automatically in
[CI](.github/workflows/ci.yml) on every push and pull request to `main`, on both
Python 3.11 and 3.12.

## Safety

- No account or password is stored — only the session cookie state is saved.
- Captchas and human checks are not bypassed; a login challenge exits and waits
  for a person.
- Only my own account is used, low-frequency, single-threaded, no scraping of
  history or other people's data.

## License

MIT — see [LICENSE](LICENSE).
