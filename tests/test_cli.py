"""CLI argument parsing, the port helper, the --version flag, and the
    serve-reachability probe."""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

from askgo import __version__
from askgo.cli import (
    _port_from_url,
    _render_result,
    _serve_reachable,
    build_parser,
    main,
)
from askgo.config import Config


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


if __name__ == "__main__":
    unittest.main()
