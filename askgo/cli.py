"""Command-line entry point.

    python -m askgo.cli ask "prompt" [--model M] [--no-save-media] [--new-session]
    python -m askgo.cli ask            # read the prompt from stdin: echo "..." | askgo ask
    python -m askgo.cli login
    python -m askgo.cli serve
    python -m askgo.cli stop
    python -m askgo.cli probe

stdout  : a single JSON object (the Result) on every path.
stderr  : human-readable logs / warnings only.
exit    : 0 ok | 1 client/generation error | 2 not logged in.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from . import __version__, ipc
from .client import AskGoClient
from .config import Config
from .errors import EXIT_CLIENT, EXIT_OK, AskGoError, Result
from .session import Session

PID_FILE = Path(".askgo/serve.pid")

# When --quiet is set, _log stays silent so a piped run keeps a clean stderr.
# main() sets it from the parsed args before dispatching a subcommand.
_QUIET = False


def _log(msg: str) -> None:
    if _QUIET:
        return
    sys.stderr.write(f"[askgo] {msg}\n")


class _VersionAction(argparse.Action):
    """Print the version as a single JSON object, then exit.

    argparse's built-in ``--version`` action prints a plain-text line, which
    would break the "always print one JSON object on stdout" contract. We also
    can't just store a flag: the subparser is required, so a bare
    ``askgo --version`` would error on the missing command. Firing the action
    during parsing (before that check) keeps the JSON contract intact.
    """

    def __init__(self, version: str, **kwargs) -> None:
        kwargs["nargs"] = 0
        kwargs["default"] = argparse.SUPPRESS
        kwargs.setdefault("help", "print the version as JSON and exit")
        super().__init__(**kwargs)
        self.version = version

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        sys.stdout.write(json.dumps({"ok": True, "version": self.version}, indent=2) + "\n")
        parser.exit(EXIT_OK)


# --------------------------------------------------------------------------
# serve helpers
# --------------------------------------------------------------------------
def _port_from_url(url: str) -> int:
    p = urlparse(url)
    return p.port or 9222


def _serve_reachable(cfg: Config, attempts: int = 3, delay_s: float = 0.5) -> bool:
    """Probe the serve CDP endpoint, retrying a few times.

    A `serve` browser takes a moment to launch Chromium and open its CDP port,
    so a single probe fired right after `serve &` can miss it and silently fall
    back to a fresh ephemeral browser (losing the "conversation carries on"
    behavior). A short retry loop makes that path reliable; the worst-case
    added latency (~1s when nothing is listening) is small next to a browser
    launch, which is the slow part anyway.
    """
    import urllib.request

    url = cfg.serve_url + "/json/version"
    attempts = max(1, attempts)
    for i in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            pass
        if i < attempts - 1:
            time.sleep(delay_s)
    return False


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------
def cmd_login(cfg: Config, args) -> Result:
    """Interactive first-time login; saves storage_state. Always headed."""
    result = Result()
    with Session(cfg) as s:
        # force headed for interactive login
        s.browser = s._pw.chromium.launch(headless=False)
        s._owns_browser = True
        s.context = s.browser.new_context()
        s.page = s.context.new_page()
        s.ensure_login(interactive=True)
    # Verify the saved state captured a real session.
    # AskGo stores auth in sessionStorage (JWT token), not cookies.
    auth_path = cfg.auth_state_file
    if auth_path.exists():
        try:
            saved = json.loads(auth_path.read_text(encoding="utf-8"))
            token = saved.get("token", "")
            if token and len(token) > 50:
                _log(f"login token saved to {auth_path} ({len(token)} chars)")
                result.ok = True
                result.session_id = "login-saved"
                return result
        except (json.JSONDecodeError, OSError):
            pass
    # Fall back to checking storage_state cookies
    state_path = cfg.state_file
    try:
        size = state_path.stat().st_size if state_path.exists() else 0
    except OSError:
        size = 0
    if size < 100:
        result.ok = False
        result.error = ("Login did not capture a session. "
                        "Please run login again and finish sign-in.")
        result.debug = {"step": "login_verify", "state_file": str(state_path),
                        "bytes": size}
        return result
    _log(f"login state saved to {state_path} ({size} bytes)")
    result.ok = True
    result.session_id = "login-saved"
    return result


def cmd_serve(cfg: Config, args) -> Result:
    """Start a long-lived browser for multi-turn `ask` over CDP."""
    result = Result()
    port = _port_from_url(cfg.serve_url)
    with Session(cfg) as s:
        s.browser = s._pw.chromium.launch(
            headless=False,
            args=[f"--remote-debugging-port={port}"],
        )
        s._owns_browser = True
        kwargs = {}
        if cfg.state_file.exists():
            kwargs["storage_state"] = str(cfg.state_file)
        s.context = s.browser.new_context(**kwargs)
        s.page = s.context.new_page()
        s.open_site()
        if s.is_logged_in():
            s.save_state()
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(os.getpid()))
        _log(f"serve running on {cfg.serve_url} (pid {os.getpid()}); Ctrl-C to stop.")
        client = AskGoClient(s.page, s.context, cfg)
        try:
            ipc.serve_loop(cfg, client, args.serve_timeout)
        except KeyboardInterrupt:
            pass
        finally:
            if PID_FILE.exists():
                PID_FILE.unlink()
    result.ok = True
    result.session_id = "serve"
    return result


def cmd_stop(cfg: Config, args) -> Result:
    """Stop a running `serve`, idempotently.

    A serve that was killed, crashed, or lost to a reboot leaves its pidfile
    behind. `stop` must be safe to run again: a stale or unparseable pidfile is
    junk to clear, not a failure, so we clean it up and report success instead
    of erroring out on the "no such process" case.
    """
    result = Result()
    if not PID_FILE.exists():
        _log("no serve pidfile; nothing to stop.")
        result.ok = True
        return result
    try:
        pid = int(PID_FILE.read_text().strip())
    except ValueError:
        _log(f"stale pidfile at {PID_FILE} (no valid pid); removed it.")
        PID_FILE.unlink()
        result.ok = True
        return result
    try:
        os.kill(pid, signal.SIGTERM)
        _log(f"stopped serve pid {pid}")
    except ProcessLookupError:
        _log(f"no serve process {pid} running; cleared the stale pidfile.")
    except (PermissionError, OSError) as exc:
        result.ok = False
        result.error = f"could not stop serve: {exc}"
        return result
    PID_FILE.unlink()
    result.ok = True
    return result


def cmd_status(cfg: Config, args) -> Result:
    """Report whether a `serve` browser is running, without launching one.

    It reads the pidfile, checks the pid is still alive, and does a single
    quick probe of the CDP endpoint, then prints the usual JSON object. Because
    it never opens a browser it is safe to run any time -- handy in a shell
    script or cron job that wants to know whether the multi-turn browser is up
    before it dispatches an `ask`.
    """
    result = Result()
    pid: int | None = None
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text().strip())
        except ValueError:
            pid = None
    # os.kill(pid, 0) is a liveness check, but pid 0 would target the whole
    # process group, so guard against it and treat it as "not alive".
    pid_alive = False
    if pid is not None and pid > 0:
        try:
            os.kill(pid, 0)
            pid_alive = True
        except OSError:
            pid_alive = False
    result.ok = True
    result.debug = {
        "pidfile": str(PID_FILE),
        "pid": pid,
        "pid_alive": pid_alive,
        "cdp_reachable": _serve_reachable(cfg, attempts=1),
    }
    return result


def cmd_auth(cfg: Config, args) -> Result:
    """Report whether a saved login session exists, without a browser.

    Like `status`, this never opens a browser, so it is safe to run any time --
    handy in a shell script or cron job that wants to know whether a session is
    on hand before it dispatches an `ask`. It mirrors `login`'s verification: a
    real JWT in the auth-state file (a token longer than 50 chars) counts as
    logged in, and otherwise a non-trivial Playwright storage_state file does.
    The result is always a report, so `ok` stays true; the details ride along in
    `debug`.
    """
    result = Result()
    auth_path = cfg.auth_state_file
    state_path = cfg.state_file

    auth_state_exists = auth_path.exists()
    token_len = 0
    token_present = False
    if auth_state_exists:
        try:
            saved = json.loads(auth_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                token = saved.get("token", "")
                if token:
                    token_present = True
                    token_len = len(token)
        except (json.JSONDecodeError, OSError):
            pass

    try:
        state_bytes = state_path.stat().st_size if state_path.exists() else 0
    except OSError:
        state_bytes = 0

    logged_in = token_len > 50 or state_bytes >= 100
    result.ok = True
    result.debug = {
        "logged_in": logged_in,
        "auth_state_file": str(auth_path),
        "auth_state_exists": auth_state_exists,
        "token_present": token_present,
        "token_len": token_len,
        "state_file": str(state_path),
        "state_file_bytes": state_bytes,
    }
    return result


def cmd_config(cfg: Config, args) -> Result:
    """Print the resolved settings as JSON, without a browser.

    Like `status` and `auth`, this never opens a browser, so it is safe to
    run any time. It is the debugging counterpart to those two: instead of
    reporting one fact about a session or a serve, it dumps every setting that
    `from_env` and the CLI overrides settled on -- base URL, model, headless,
    timeouts, the state/media/debug paths, the CDP endpoint, and the rest.
    The settings ride along under `debug["settings"]` so they never collide
    with the top-level result fields, and the four paths are normalized to
    POSIX strings so the JSON is stable across platforms.
    """
    result = Result()
    result.ok = True
    result.debug = {
        "settings": {
            "base_url": cfg.base_url,
            "default_model": cfg.default_model,
            "headless": cfg.headless,
            "timeout_ms": cfg.timeout_ms,
            "state_file": cfg.state_file.as_posix(),
            "auth_state_file": cfg.auth_state_file.as_posix(),
            "media_dir": cfg.media_dir.as_posix(),
            "debug_dir": cfg.debug_dir.as_posix(),
            "serve_url": cfg.serve_url,
            "user_agent": cfg.user_agent,
            "login_timeout_s": cfg.login_timeout_s,
            "new_session": cfg.new_session,
            "save_media": cfg.save_media,
            "use_serve": cfg.use_serve,
        }
    }
    return result


def cmd_probe(cfg: Config, args) -> Result:
    """Dump candidate selectors to help fill in selectors.py."""
    result = Result()
    if args.headed:
        cfg.headless = False  # --headed forces a visible browser
    with Session(cfg) as s:
        s.connect_ephemeral()
        s.open_site()
        data = s.page.evaluate(
            """() => {
              const out = {buttons: [], inputs: [], roles: {}, dataAttrs: []};
              document.querySelectorAll('button,[role="button"]').forEach(b => {
                const name = (b.getAttribute('aria-label')||b.textContent||'').trim().slice(0,40);
                out.buttons.push({name, role: b.getAttribute('role')});
              });
              document.querySelectorAll('input,textarea,[contenteditable]').forEach(i => {
                out.inputs.push({tag: i.tagName, placeholder: i.getAttribute('placeholder'),
                  aria: i.getAttribute('aria-label'), role: i.getAttribute('role')});
              });
              document.querySelectorAll('[data-role],[data-message-role],[data-testid]').forEach(e => {
                out.dataAttrs.push({tag: e.tagName,
                  data_role: e.getAttribute('data-role'),
                  data_message_role: e.getAttribute('data-message-role'),
                  data_testid: e.getAttribute('data-testid')});
              });
              return out;
            }"""
        )
        out_path = cfg.debug_dir / f"probe_{int(time.time())}.json"
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        _log(f"probe written to {out_path}")
        result.ok = True
        result.debug = {"probe_file": str(out_path)}
        result.reply = json.dumps(data, ensure_ascii=False)
    return result


def cmd_ask(cfg: Config, args) -> tuple[Result, int]:
    cfg.use_serve = args.serve or _serve_reachable(cfg)
    cfg.new_session = args.new_session
    cfg.save_media = not args.no_save_media
    if args.headed:
        cfg.headless = False  # --headed forces a visible browser
    model = args.model or cfg.default_model
    prompt = args.prompt
    if prompt is None or prompt == "-":
        # No prompt on the command line: read it from stdin so
        # `echo "..." | askgo ask` and `askgo ask -` both work.
        prompt = sys.stdin.read()
    if not prompt.strip():
        raise AskGoError(
            "No prompt given (pass it as an argument or pipe it in via stdin).",
            exit_code=EXIT_CLIENT,
            step="prompt",
        )
    if cfg.use_serve:
        _log(f"dispatching to serve at {cfg.serve_url}")
        data = ipc.send_request(
            cfg, prompt, model, cfg.new_session, cfg.save_media, timeout_s=360.0
        )
        result = Result(
            ok=data.get("ok", False),
            model=data.get("model"),
            reply=data.get("reply"),
            media=data.get("media", []),
            error=data.get("error"),
            debug=data.get("debug", {}),
        )
        exit_code = data.get("exit_code", EXIT_OK if result.ok else EXIT_CLIENT)
        return result, exit_code
    # Ephemeral: fresh browser + fresh conversation for this single run.
    result = Result()
    with Session(cfg) as s:
        s.connect_ephemeral()
        s.ensure_login(interactive=False)
        client = AskGoClient(s.page, s.context, cfg)
        if cfg.new_session:
            client.start_new_conversation()
        chosen = client.select_model(model)
        client.send(prompt)
        text = client.wait_for_reply()
        media = client.extract_media(save=cfg.save_media)
        if not text and not media:
            shot = client._shot("empty_reply")
            raise AskGoError(
                "Reply was empty (no text and no media).",
                exit_code=EXIT_CLIENT,
                step="extract_text",
                selector="assistant_message",
                screenshot=shot,
            )
    result.ok = True
    result.model = chosen or None
    result.reply = text or None
    result.media = media
    return result, EXIT_OK


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="askgo", description="Drive askgo.ai via Playwright.")
    p.add_argument("--version", action=_VersionAction, version=__version__)
    p.add_argument("--base-url", dest="base_url")
    p.add_argument("--state-file", dest="state_file")
    p.add_argument("--timeout", dest="timeout", type=int)
    p.add_argument("--compact", "--json", action="store_true",
                   help="print the result as one single-line JSON object "
                        "instead of the default indented form "
                        "(handy for piping to jq)")
    p.add_argument("--output", dest="output", default=None,
                   help="also write the result JSON to this file (a tee; "
                        "stdout still gets it); parent dirs are created")
    p.add_argument("--quiet", action="store_true",
                   help="keep stderr clean: skip the [askgo] log lines so a "
                        "piped run has nothing on stderr (the JSON result "
                        "still goes to stdout)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("ask", help="send a prompt and get a reply (JSON on stdout)")
    pa.add_argument(
        "prompt",
        nargs="?",
        help="the prompt text; omit it (or pass -) to read it from stdin",
    )
    pa.add_argument("--model", default="")
    pa.add_argument("--no-save-media", action="store_true", help="return media links only")
    pa.add_argument("--new-session", action="store_true", help="start a fresh conversation")
    pa.add_argument("--serve", action="store_true", help="force connecting to a running serve")
    pa.add_argument("--headed", action="store_true", help="run the browser visibly")

    sub.add_parser("login", help="interactive first-time login; saves state")

    ps = sub.add_parser("serve", help="start a long-lived browser for multi-turn")
    ps.add_argument("--serve-timeout", type=int, default=0, help="auto-stop after N seconds (0=until Ctrl-C)")

    sub.add_parser("stop", help="stop a running serve")

    sub.add_parser("status", help="report whether a serve is running; no browser")

    sub.add_parser("auth", help="report whether a saved login session exists; no browser")

    sub.add_parser("config", help="print the resolved settings as JSON; no browser")

    pp = sub.add_parser("probe", help="dump candidate selectors to debug/")
    pp.add_argument("--headed", action="store_true")

    return p


def _render_result(result: Result, compact: bool) -> str:
    """Serialize a Result to the one JSON object printed on stdout.

    ``compact`` collapses it to a single line (handy for piping or teeing
    into a log file); the default keeps the indented, human-readable form.
    """
    indent = None if compact else 2
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=indent)


def _write_output(path: str, rendered: str) -> None:
    """Tee the rendered result to a file, on top of stdout.

    The write is best-effort: a bad path or a read-only directory logs a
    warning on stderr but never breaks the "always print one JSON object on
    stdout" contract, so a failed log file can't cost you the run's result.
    """
    out = Path(path)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered + "\n", encoding="utf-8")
        _log(f"result written to {out}")
    except OSError as exc:
        _log(f"could not write result to {path}: {exc}")


def main(argv=None) -> int:
    global _QUIET
    parser = build_parser()
    args = parser.parse_args(argv)
    _QUIET = args.quiet
    cfg = Config.from_env()
    if args.base_url:
        cfg.base_url = args.base_url.rstrip("/")
    if args.state_file:
        cfg.state_file = Path(args.state_file)
    if args.timeout:
        cfg.timeout_ms = args.timeout
    cfg.ensure_dirs()

    result = Result()
    exit_code = EXIT_OK
    try:
        if args.cmd == "ask":
            result, exit_code = cmd_ask(cfg, args)
        elif args.cmd == "login":
            result = cmd_login(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "serve":
            result = cmd_serve(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "stop":
            result = cmd_stop(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "status":
            result = cmd_status(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "auth":
            result = cmd_auth(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "config":
            result = cmd_config(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
        elif args.cmd == "probe":
            result = cmd_probe(cfg, args)
            exit_code = EXIT_OK if result.ok else EXIT_CLIENT
    except AskGoError as exc:
        result.ok = False
        result.error = exc.message
        result.debug = {
            "step": exc.step,
            "selector": exc.selector,
            "screenshot": exc.screenshot,
        }
        exit_code = exc.exit_code
    except Exception as exc:  # noqa: BLE001 - never crash without JSON
        result.ok = False
        result.error = f"unexpected error: {exc}"
        exit_code = EXIT_CLIENT

    rendered = _render_result(result, args.compact)
    sys.stdout.write(rendered + "\n")
    if args.output:
        _write_output(args.output, rendered)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
