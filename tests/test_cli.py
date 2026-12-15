"""CLI argument parsing, the port helper, the --version flag, and the
    serve-reachability probe."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from askgo import __version__
from askgo.cli import (
    _log,
    _port_from_url,
    _render_result,
    _serve_reachable,
    build_parser,
    cmd_ask,
    cmd_auth,
    cmd_config,
    cmd_probe,
    cmd_status,
    cmd_stop,
    main,
)
from askgo.config import Config
from askgo.errors import EXIT_CLIENT, AskGoError


class TestParser(unittest.TestCase):
    def test_ask_with_flags(self):
        args = build_parser().parse_args(
            ["ask", "hello", "--model", "gpt-x", "--no-save-media",
             "--new-session", "--headed"])
        self.assertEqual(args.cmd, "ask")
        self.assertEqual(args.prompt, "hello")
        self.assertEqual(args.model, "gpt-x")
        self.assertTrue(args.no_save_media)
        self.assertTrue(args.new_session)
        self.assertTrue(args.headed)

    def test_serve_timeout_default(self):
        args = build_parser().parse_args(["serve"])
        self.assertEqual(args.cmd, "serve")
        self.assertEqual(args.serve_timeout, 0)

    def test_missing_command_fails(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args([])

    def test_global_flags(self):
        args = build_parser().parse_args(
            ["--base-url", "https://example.com/", "--timeout", "5000",
             "ask", "hi"])
        self.assertEqual(args.base_url, "https://example.com/")
        self.assertEqual(args.timeout, 5000)

    def test_compact_flag(self):
        self.assertTrue(build_parser().parse_args(["--compact", "ask", "hi"]).compact)
        self.assertFalse(build_parser().parse_args(["ask", "hi"]).compact)

    def test_json_alias_sets_compact(self):
        # --json is an alias for --compact: both collapse to one line
        self.assertTrue(build_parser().parse_args(["--json", "ask", "hi"]).compact)
        self.assertFalse(build_parser().parse_args(["ask", "hi"]).compact)

    def test_ask_prompt_optional(self):
        # `ask` with no positional leaves prompt unset so it can come from stdin
        args = build_parser().parse_args(["ask"])
        self.assertEqual(args.cmd, "ask")
        self.assertIsNone(args.prompt)


class TestPortFromUrl(unittest.TestCase):
    def test_default_port(self):
        self.assertEqual(_port_from_url("http://127.0.0.1:9222"), 9222)

    def test_missing_port_falls_back(self):
        self.assertEqual(_port_from_url("http://127.0.0.1"), 9222)


class TestVersion(unittest.TestCase):
    def test_version_prints_single_json_object(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        payload = json.loads(buf.getvalue())  # must be one parseable JSON object
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], __version__)


class TestCompactOutput(unittest.TestCase):
    """--compact collapses the result to one line; the default stays indented."""

    def test_compact_is_single_line(self):
        from askgo.errors import Result
        r = Result(ok=True, model="gpt-x", reply="hi", media=["http://x/a.png"])
        line = _render_result(r, compact=True)
        self.assertNotIn("\n", line)
        self.assertEqual(json.loads(line)["reply"], "hi")

    def test_default_is_indented(self):
        from askgo.errors import Result
        out = _render_result(Result(ok=True, reply="hi"), compact=False)
        self.assertIn("\n", out)
        self.assertEqual(json.loads(out)["reply"], "hi")


class _Ctx:
    """A minimal context-manager stand-in for urllib's response object."""

    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestServeReachable(unittest.TestCase):
    """The serve probe retries a few times instead of giving up on one miss."""

    def test_retries_until_reachable(self):
        cfg = Config()
        calls = {"n": 0}

        def fake_urlopen(url, timeout=2):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("serve not up yet")
            return _Ctx(200)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("askgo.cli.time.sleep", return_value=None):
            self.assertTrue(_serve_reachable(cfg, attempts=3, delay_s=0.5))
        self.assertEqual(calls["n"], 3)

    def test_gives_up_after_attempts(self):
        cfg = Config()
        calls = {"n": 0}

        def fake_urlopen(url, timeout=2):
            calls["n"] += 1
            raise ConnectionError("nothing listening")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("askgo.cli.time.sleep", return_value=None):
            self.assertFalse(_serve_reachable(cfg, attempts=3, delay_s=0.5))
        self.assertEqual(calls["n"], 3)


class TestStop(unittest.TestCase):
    """`stop` is idempotent: a missing or stale pidfile is not a failure."""

    def test_no_pidfile_is_ok(self):
        cfg = Config()
        with mock.patch("askgo.cli.PID_FILE", Path("/definitely/missing/serve.pid")):
            result = cmd_stop(cfg, None)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error)

    def test_stale_pidfile_is_cleared(self):
        """A dead pid (killed/crashed/reboot) is 'already stopped', not an error."""
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "serve.pid"
            pidfile.write_text("4242", encoding="utf-8")
            with mock.patch("askgo.cli.PID_FILE", pidfile), \
                 mock.patch("askgo.cli.os.kill", side_effect=ProcessLookupError()):
                result = cmd_stop(cfg, None)
            self.assertTrue(result.ok)
            self.assertIsNone(result.error)
            self.assertFalse(pidfile.exists())

    def test_malformed_pidfile_is_cleared(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "serve.pid"
            pidfile.write_text("not-a-pid", encoding="utf-8")
            with mock.patch("askgo.cli.PID_FILE", pidfile):
                result = cmd_stop(cfg, None)
            self.assertTrue(result.ok)
            self.assertFalse(pidfile.exists())

    def test_live_process_stopped_and_cleared(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "serve.pid"
            pidfile.write_text("4242", encoding="utf-8")
            with mock.patch("askgo.cli.PID_FILE", pidfile), \
                 mock.patch("askgo.cli.os.kill", return_value=None):
                result = cmd_stop(cfg, None)
            self.assertTrue(result.ok)
            self.assertFalse(pidfile.exists())


class TestStatus(unittest.TestCase):
    """`status` reports serve health without launching a browser."""

    def test_no_pidfile(self):
        cfg = Config()
        with mock.patch("askgo.cli.PID_FILE", Path("/definitely/missing/serve.pid")), \
             mock.patch("askgo.cli._serve_reachable", return_value=False):
            result = cmd_status(cfg, None)
        self.assertTrue(result.ok)
        self.assertIsNone(result.error)
        self.assertIsNone(result.debug["pid"])
        self.assertFalse(result.debug["pid_alive"])
        self.assertFalse(result.debug["cdp_reachable"])

    def test_live_pid_is_reported(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "serve.pid"
            pidfile.write_text(str(os.getpid()), encoding="utf-8")
            with mock.patch("askgo.cli.PID_FILE", pidfile), \
                 mock.patch("askgo.cli._serve_reachable", return_value=True):
                result = cmd_status(cfg, None)
        self.assertTrue(result.ok)
        self.assertEqual(result.debug["pid"], os.getpid())
        self.assertTrue(result.debug["pid_alive"])
        self.assertTrue(result.debug["cdp_reachable"])

    def test_stale_pidfile_is_not_a_failure(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d) / "serve.pid"
            pidfile.write_text("not-a-pid", encoding="utf-8")
            with mock.patch("askgo.cli.PID_FILE", pidfile), \
                 mock.patch("askgo.cli._serve_reachable", return_value=False):
                result = cmd_status(cfg, None)
        self.assertTrue(result.ok)
        self.assertIsNone(result.debug["pid"])
        self.assertFalse(result.debug["pid_alive"])


class TestAuth(unittest.TestCase):
    """`auth` reports whether a saved login session exists, without a browser."""

    def _run(self, auth_path, state_path):
        cfg = Config()
        cfg.auth_state_file = auth_path
        cfg.state_file = state_path
        with mock.patch("askgo.cli.Session") as session_cls:
            result = cmd_auth(cfg, None)
        session_cls.assert_not_called()  # no browser is launched
        return result

    def test_no_state_is_not_logged_in(self):
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            state_path = Path(d) / "storage_state.json"
            result = self._run(auth_path, state_path)
        self.assertTrue(result.ok)
        self.assertFalse(result.debug["logged_in"])
        self.assertFalse(result.debug["auth_state_exists"])
        self.assertFalse(result.debug["token_present"])
        self.assertEqual(result.debug["token_len"], 0)
        self.assertEqual(result.debug["state_file_bytes"], 0)

    def test_valid_token_is_logged_in(self):
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            auth_path.write_text(json.dumps({"token": "x" * 60}), encoding="utf-8")
            state_path = Path(d) / "storage_state.json"
            result = self._run(auth_path, state_path)
        self.assertTrue(result.ok)
        self.assertTrue(result.debug["logged_in"])
        self.assertTrue(result.debug["auth_state_exists"])
        self.assertTrue(result.debug["token_present"])
        self.assertEqual(result.debug["token_len"], 60)

    def test_short_token_is_not_enough(self):
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            auth_path.write_text(json.dumps({"token": "short"}), encoding="utf-8")
            state_path = Path(d) / "storage_state.json"
            result = self._run(auth_path, state_path)
        self.assertTrue(result.ok)
        self.assertFalse(result.debug["logged_in"])
        self.assertTrue(result.debug["token_present"])
        self.assertEqual(result.debug["token_len"], 5)

    def test_big_storage_state_is_logged_in(self):
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            state_path = Path(d) / "storage_state.json"
            state_path.write_text("x" * 200, encoding="utf-8")
            result = self._run(auth_path, state_path)
        self.assertTrue(result.ok)
        self.assertTrue(result.debug["logged_in"])
        self.assertFalse(result.debug["auth_state_exists"])
        self.assertEqual(result.debug["state_file_bytes"], 200)

    def test_malformed_auth_file_does_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            auth_path.write_text("{not valid json", encoding="utf-8")
            state_path = Path(d) / "storage_state.json"
            result = self._run(auth_path, state_path)
        self.assertTrue(result.ok)
        self.assertFalse(result.debug["logged_in"])
        self.assertFalse(result.debug["token_present"])

    def test_auth_is_browser_free(self):
        # Even with a valid session on disk, the check is purely file-based.
        with tempfile.TemporaryDirectory() as d:
            auth_path = Path(d) / "auth_state.json"
            auth_path.write_text(json.dumps({"token": "x" * 60}), encoding="utf-8")
            state_path = Path(d) / "storage_state.json"
            cfg = Config()
            cfg.auth_state_file = auth_path
            cfg.state_file = state_path
            with mock.patch("askgo.cli.Session") as session_cls:
                result = cmd_auth(cfg, None)
            session_cls.assert_not_called()
            self.assertTrue(result.debug["logged_in"])


class TestConfig(unittest.TestCase):
    """`config` dumps the resolved settings as JSON, without a browser."""

    EXPECTED_KEYS = {
        "base_url", "default_model", "headless", "timeout_ms",
        "state_file", "auth_state_file", "media_dir", "debug_dir",
        "serve_url", "user_agent", "login_timeout_s", "new_session",
        "save_media", "use_serve",
    }

    def _run(self, cfg):
        with mock.patch("askgo.cli.Session") as session_cls:
            result = cmd_config(cfg, None)
        session_cls.assert_not_called()  # no browser is launched
        return result

    def test_parser_accepts_config(self):
        args = build_parser().parse_args(["config"])
        self.assertEqual(args.cmd, "config")

    def test_dumps_every_setting(self):
        result = self._run(Config())
        self.assertTrue(result.ok)
        self.assertEqual(set(result.debug["settings"]), self.EXPECTED_KEYS)

    def test_defaults_match_config(self):
        s = self._run(Config()).debug["settings"]
        self.assertEqual(s["base_url"], "https://askgo.co")
        self.assertTrue(s["headless"])
        self.assertEqual(s["timeout_ms"], 60000)
        self.assertEqual(s["login_timeout_s"], 600)
        self.assertEqual(s["serve_url"], "http://127.0.0.1:9222")

    def test_paths_are_posix_strings(self):
        s = self._run(Config()).debug["settings"]
        for key in ("state_file", "auth_state_file", "media_dir", "debug_dir"):
            self.assertIsInstance(s[key], str)
            self.assertNotIn("\\", s[key])

    def test_config_is_browser_free(self):
        # Even with an override, the dump never opens a browser.
        cfg = Config()
        cfg.base_url = "https://example.test"
        with mock.patch("askgo.cli.Session") as session_cls:
            result = cmd_config(cfg, None)
        session_cls.assert_not_called()
        self.assertEqual(result.debug["settings"]["base_url"], "https://example.test")


class TestProbeHeaded(unittest.TestCase):
    """`probe --headed` must actually run the browser visibly.

    The flag is parsed for `probe` just like `ask`, but `cmd_probe` used to
    ignore it, so `askgo probe --headed` stayed headless. The fake Session
    records the `cfg.headless` value seen when the ephemeral browser is
    launched, which is the moment the headless decision is made.
    """

    def _run_probe(self, headed: bool, cfg: Config):
        captured: dict = {}

        class _FakePage:
            def evaluate(self, script, *args, **kwargs):
                return {}

        class _FakeSession:
            def __init__(self, cfg):
                self.cfg = cfg
                self.page = _FakePage()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def connect_ephemeral(self):
                captured["headless"] = self.cfg.headless

            def open_site(self):
                pass

        args = mock.Mock()
        args.headed = headed
        with mock.patch("askgo.cli.Session", _FakeSession), \
             tempfile.TemporaryDirectory() as d:
            cfg.debug_dir = Path(d)
            result = cmd_probe(cfg, args)
        return result, captured

    def test_probe_headed_forces_visible_browser(self):
        cfg = Config()
        self.assertTrue(cfg.headless)  # default is headless
        result, captured = self._run_probe(True, cfg)
        self.assertTrue(result.ok)
        self.assertFalse(captured.get("headless"))

    def test_probe_default_stays_headless(self):
        cfg = Config()
        result, captured = self._run_probe(False, cfg)
        self.assertTrue(result.ok)
        self.assertTrue(captured.get("headless"))


class TestAskStdin(unittest.TestCase):
    """`ask` reads the prompt from stdin when it is omitted or given as `-`.

    This makes `echo "..." | askgo ask` and `askgo ask -` work. The tests take
    the serve path (no browser) by faking `ipc.send_request` and capturing the
    prompt it is handed.
    """

    def _run_ask(self, argv, stdin_text, model="m"):
        captured = {}

        def fake_send_request(cfg, prompt, *args, **kwargs):
            captured["prompt"] = prompt
            return {"ok": True, "model": model, "reply": "ok", "media": [],
                    "exit_code": 0}

        args = build_parser().parse_args(argv)
        with mock.patch("askgo.cli.sys.stdin", io.StringIO(stdin_text)), \
             mock.patch("askgo.cli._serve_reachable", return_value=True), \
             mock.patch("askgo.cli.ipc.send_request", side_effect=fake_send_request):
            result, exit_code = cmd_ask(Config(), args)
        return result, exit_code, captured

    def test_omitted_prompt_reads_stdin(self):
        result, exit_code, captured = self._run_ask(["ask"], "hello from stdin")
        self.assertTrue(result.ok)
        self.assertEqual(exit_code, 0)
        self.assertEqual(captured["prompt"], "hello from stdin")

    def test_dash_reads_stdin(self):
        result, exit_code, captured = self._run_ask(["ask", "-"], "via dash")
        self.assertTrue(result.ok)
        self.assertEqual(captured["prompt"], "via dash")

    def test_explicit_prompt_ignores_stdin(self):
        # A prompt on the command line wins; stdin is never read.
        result, exit_code, captured = self._run_ask(["ask", "the arg"], "ignored")
        self.assertTrue(result.ok)
        self.assertEqual(captured["prompt"], "the arg")

    def test_empty_prompt_raises(self):
        args = build_parser().parse_args(["ask"])
        with mock.patch("askgo.cli.sys.stdin", io.StringIO("   \n")), \
             mock.patch("askgo.cli._serve_reachable", return_value=True), \
             mock.patch("askgo.cli.ipc.send_request") as send:
            with self.assertRaises(AskGoError) as ctx:
                cmd_ask(Config(), args)
        self.assertEqual(ctx.exception.exit_code, EXIT_CLIENT)
        send.assert_not_called()


class TestOutput(unittest.TestCase):
    """`--output` tees the result JSON to a file as well as stdout."""

    def _run(self, argv, tmp):
        cfg = Config()
        cfg.state_file = Path(tmp) / "storage_state.json"
        cfg.auth_state_file = Path(tmp) / "auth_state.json"
        cfg.media_dir = Path(tmp) / "media"
        cfg.debug_dir = Path(tmp) / "debug"
        buf = io.StringIO()
        with mock.patch("askgo.cli.Config.from_env", return_value=cfg), \
             redirect_stdout(buf):
            exit_code = main(argv)
        return exit_code, buf.getvalue()

    def test_output_flag_parsed(self):
        args = build_parser().parse_args(["--output", "run.json", "ask", "hi"])
        self.assertEqual(args.output, "run.json")
        self.assertIsNone(build_parser().parse_args(["ask", "hi"]).output)

    def test_output_writes_file_and_stdout(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "nested" / "run.json"
            exit_code, stdout = self._run(["--output", str(out), "auth"], d)
            self.assertEqual(exit_code, 0)
            # stdout still gets the JSON (the tee keeps both)
            self.assertEqual(json.loads(stdout)["ok"], True)
            # the file got the same object, with the parent dir created
            self.assertTrue(out.exists())
            file_obj = json.loads(out.read_text())
        self.assertEqual(file_obj["ok"], True)

    def test_output_bad_path_is_best_effort(self):
        # A path whose parent is a file can't be created; the write is
        # best-effort, so the run still succeeds and stdout still gets JSON.
        with tempfile.TemporaryDirectory() as d:
            blocker = Path(d) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            out = blocker / "run.json"
            exit_code, stdout = self._run(["--output", str(out), "auth"], d)
        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(stdout)["ok"], True)


class TestQuiet(unittest.TestCase):
    """`--quiet` silences the [askgo] log lines on stderr for a clean pipe.

    The flag is checked in the single `_log` choke point, so every
    subcommand's log line is covered. The JSON result still goes to stdout,
    so the "one JSON object on stdout" contract is unchanged.
    """

    def test_quiet_flag_parsed(self):
        self.assertTrue(build_parser().parse_args(["--quiet", "ask", "hi"]).quiet)
        self.assertFalse(build_parser().parse_args(["ask", "hi"]).quiet)

    def test_log_suppressed_when_quiet(self):
        with mock.patch("askgo.cli._QUIET", True), \
             mock.patch("sys.stderr", io.StringIO()) as err:
            _log("should stay hidden")
        self.assertEqual(err.getvalue(), "")

    def test_log_shown_by_default(self):
        with mock.patch("askgo.cli._QUIET", False), \
             mock.patch("sys.stderr", io.StringIO()) as err:
            _log("a log line")
        self.assertIn("[askgo] a log line", err.getvalue())

    def _run_stop(self, argv, tmp):
        pidfile = Path(tmp) / "serve.pid"  # not created -> "nothing to stop"
        cfg = Config()
        cfg.state_file = Path(tmp) / "storage_state.json"
        cfg.auth_state_file = Path(tmp) / "auth_state.json"
        cfg.media_dir = Path(tmp) / "media"
        cfg.debug_dir = Path(tmp) / "debug"
        buf = io.StringIO()
        with mock.patch("askgo.cli.PID_FILE", pidfile), \
             mock.patch("askgo.cli.Config.from_env", return_value=cfg), \
             mock.patch("sys.stderr", buf), \
             redirect_stdout(io.StringIO()):
            exit_code = main(argv)
        return exit_code, buf.getvalue()

    def test_quiet_silences_a_run(self):
        # `stop` with no pidfile logs one line; --quiet keeps stderr empty.
        with tempfile.TemporaryDirectory() as d:
            exit_code, stderr = self._run_stop(["--quiet", "stop"], d)
        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr, "")

    def test_run_logs_by_default(self):
        # The same `stop` with no pidfile logs to stderr unless --quiet is set.
        with tempfile.TemporaryDirectory() as d:
            exit_code, stderr = self._run_stop(["stop"], d)
        self.assertEqual(exit_code, 0)
        self.assertIn("[askgo]", stderr)


if __name__ == "__main__":
    unittest.main()
