"""Tests for media extraction (askgo/media.py).

This module had no coverage. The tests lock in the two things the module's
docstring promises: media is classified by its URL extension, and a single
failing download never blocks the rest -- the failed item is recorded with
ok=false and a reason while the others still come through.

They run with plain `python -m unittest` and need no browser: the Playwright
page / context objects are replaced by tiny fakes that mimic just the handful
of methods extract_media actually calls.
"""
import tempfile
import unittest
from pathlib import Path

from askgo import media
from askgo.config import Config


class FakeElement:
    """Stand-in for a Playwright element: hands back src/href on request."""

    def __init__(self, src=None, href=None):
        self._src = src
        self._href = href

    def get_attribute(self, name):
        if name == "src":
            return self._src
        if name == "href":
            return self._href
        return None


class FakeLocator:
    """Stand-in for a Playwright locator over a fixed list of elements."""

    def __init__(self, elements):
        self._elements = elements

    def count(self):
        return len(self._elements)

    @property
    def last(self):
        return FakeLocator(self._elements)

    def locator(self, selector):
        return FakeLocator(self._elements)

    def nth(self, i):
        return self._elements[i]


class FakePage:
    """Stand-in for a Playwright page; .locator('body') is the whole-page scope."""

    def __init__(self, body_elements):
        self._body = body_elements

    def locator(self, selector):
        return FakeLocator(self._body)


class FakeSelectors:
    """Stand-in for Selectors: .assistant(page) yields the latest message's media."""

    media_selector = "img,video,audio"

    def __init__(self, assistant_elements):
        self._assistant = assistant_elements

    def assistant(self, page):
        return FakeLocator(self._assistant)


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    def body(self):
        return self._body


class FakeRequest:
    """Records which URLs were fetched so a test can assert 'nothing was downloaded'."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        status, body = self.responses[url]
        return FakeResponse(status, body)


class FakeContext:
    def __init__(self, responses):
        self.request = FakeRequest(responses)


class TestKindForUrl(unittest.TestCase):
    def test_known_extensions_map_to_their_kind(self):
        self.assertEqual(media._kind_for_url("http://x/a.png"), "image")
        self.assertEqual(media._kind_for_url("http://x/a.jpeg"), "image")
        self.assertEqual(media._kind_for_url("http://x/v.mp4"), "video")
        self.assertEqual(media._kind_for_url("http://x/v.webm"), "video")
        self.assertEqual(media._kind_for_url("http://x/song.mp3"), "audio")
        self.assertEqual(media._kind_for_url("http://x/song.wav"), "audio")

    def test_query_string_is_ignored(self):
        self.assertEqual(media._kind_for_url("http://x/a.png?token=abc"), "image")

    def test_match_is_case_insensitive(self):
        self.assertEqual(media._kind_for_url("http://x/A.PNG"), "image")
        self.assertEqual(media._kind_for_url("http://x/SONG.MP3"), "audio")

    def test_unknown_extension_defaults_to_image(self):
        self.assertEqual(media._kind_for_url("http://x/file.xyz"), "image")
        self.assertEqual(media._kind_for_url(""), "image")


class TestExtractMedia(unittest.TestCase):
    def _cfg(self, media_dir):
        return Config(media_dir=Path(media_dir))

    def test_no_media_returns_empty_list(self):
        with tempfile.TemporaryDirectory() as d:
            page = FakePage(body_elements=[])
            ctx = FakeContext({})
            sels = FakeSelectors(assistant_elements=[])
            self.assertEqual(media.extract_media(page, ctx, self._cfg(d), sels), [])

    def test_save_false_reports_ok_without_downloading(self):
        with tempfile.TemporaryDirectory() as d:
            el = FakeElement(src="http://x/a.png")
            page = FakePage(body_elements=[el])
            ctx = FakeContext({})
            sels = FakeSelectors(assistant_elements=[el])
            out = media.extract_media(page, ctx, self._cfg(d), sels, save=False)
            self.assertEqual(len(out), 1)
            self.assertTrue(out[0]["ok"])
            self.assertIsNone(out[0]["path"])
            self.assertIsNone(out[0]["reason"])
            self.assertEqual(ctx.request.calls, [])  # nothing was fetched

    def test_one_failed_download_does_not_block_the_rest(self):
        with tempfile.TemporaryDirectory() as d:
            bad = FakeElement(src="http://x/b.png")
            good = FakeElement(src="http://x/a.png")
            responses = {
                "http://x/b.png": (500, b""),
                "http://x/a.png": (200, b"PNGDATA"),
            }
            page = FakePage(body_elements=[bad, good])
            ctx = FakeContext(responses)
            sels = FakeSelectors(assistant_elements=[bad, good])
            out = media.extract_media(page, ctx, self._cfg(d), sels)
            # both items are present -- the failure was recorded, not dropped
            self.assertEqual(len(out), 2)
            self.assertFalse(out[0]["ok"])
            self.assertIn("500", out[0]["reason"])
            self.assertIsNone(out[0]["path"])
            # the good one still came through and was written to disk
            self.assertTrue(out[1]["ok"])
            self.assertIsNotNone(out[1]["path"])
            self.assertTrue(Path(out[1]["path"]).exists())

    def test_data_urls_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            data = FakeElement(src="data:image/png;base64,AAAA")
            good = FakeElement(src="http://x/a.png")
            responses = {"http://x/a.png": (200, b"PNGDATA")}
            page = FakePage(body_elements=[data, good])
            ctx = FakeContext(responses)
            sels = FakeSelectors(assistant_elements=[data, good])
            out = media.extract_media(page, ctx, self._cfg(d), sels)
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]["url"], "http://x/a.png")
            self.assertTrue(out[0]["ok"])

    def test_falls_back_to_whole_page_when_no_assistant_media(self):
        with tempfile.TemporaryDirectory() as d:
            good = FakeElement(src="http://x/a.png")
            responses = {"http://x/a.png": (200, b"PNGDATA")}
            page = FakePage(body_elements=[good])
            ctx = FakeContext(responses)
            sels = FakeSelectors(assistant_elements=[])  # no media in the reply
            out = media.extract_media(page, ctx, self._cfg(d), sels)
            self.assertEqual(len(out), 1)
            self.assertTrue(out[0]["ok"])


if __name__ == "__main__":
    unittest.main()
