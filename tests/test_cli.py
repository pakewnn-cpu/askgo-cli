"""CLI argument parsing, the port helper, and the --version flag."""
import io
import json
import unittest
from contextlib import redirect_stdout

from askgo import __version__
from askgo.cli import _port_from_url, build_parser, main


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


if __name__ == "__main__":
    unittest.main()
