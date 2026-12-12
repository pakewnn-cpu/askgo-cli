# 30-day retrospective

This was supposed to be a 30-day plan to build a local AI desktop on macOS. It
turned into two small repos. This is the honest version: what actually got
built, where it got stuck, and what's next.

## What I built

**A guide I could follow myself (`desktop-tutorial`).**
A hands-on guide to setting up a "desktop AI assistant + local model" on macOS
from scratch: environment setup, running a local model with Ollama, wiring up a
desktop assistant, and an everyday AI workflow. I added the helper scripts I
actually needed (`check-model.sh`, `backup-config.sh`, `ollama-disk.sh`), a few
screenshots, and a FAQ of real errors I hit -- the model shows in `ollama list`
but the server is down, the app can't reach the model but `curl` works, a first
`git push` asking for a password. I translated the whole thing to English so it
could be read by anyone.

**A tool I could live with (`askgo-cli`).**
The guide was useful, but what I actually wanted was a way to drive the
askgo.co web UI from the terminal, so a coding agent could send prompts and get
structured JSON back instead of me clicking around. So the work moved there.
It grew from a first Playwright client into a small CLI with:
- a `serve`/`ask` bridge that keeps multi-turn context across short-lived calls,
- a batch of CLI ergonomics (`--compact`/`--json`, `--version`, `status`,
  `auth`, reading the prompt from stdin, an idempotent `stop`, a `serve`
  reachability retry, a `--headed` probe),
- a browser-free test suite (IPC, selectors, media, config, CLI) so the tests
  run on any machine without a browser,
- CI with a Python matrix and a release workflow,
- and two earlier tagged releases, v0.1.0 and v0.2.0.

This retrospective is the v0.3.0 capstone.

## Where I got stuck

- **The CI runner moved under me.** The GitHub runner image switched to
  ubuntu-26.04, which no longer ships Python 3.9 (it's past end-of-life). CI
  went red in the "Set up Python 3.9" step, before any test ran -- not my code,
  but I still had to fix it, so I dropped 3.9 from the matrix and pinned to
  actively supported versions. Lesson: pin to versions that are actually
  maintained.
- **A crash before the contract.** A bare `int()` on a numeric `.env` value
  would raise a traceback before the CLI could print its one JSON object,
  because the config is built before the error handler. I made config parsing
  fail soft (fall back to the default, warn on stderr) instead of crashing.
- **Hand-tuned selectors.** The page selectors are tuned by hand against the
  real page, so a careless edit could silently stop matching a real control.
  I locked them in with a browser-free regression suite.
- **The plan and the work drifted.** The 30-day plan was written for
  `desktop-tutorial`, but the work naturally migrated to `askgo-cli` once I
  wanted a tool, not just a guide. That's the honest part: the guide was the
  starting point, and the tool is where the momentum went.

## What's next

- A `--output FILE` to tee the JSON result to a file.
- Decide whether to bump `requires-python` off 3.9 to match the CI matrix, or
  keep it permissive.
- Keep the test suites browser-free so they run anywhere, and keep `main`
  green at all times.
- A small, real contribution to a project I actually use (Playwright or Ollama)
  -- a doc fix or a tiny PR, one problem at a time.

That's it. Not a lot, but it's all real, and `main` is green.
