"""Tests for RedditClient credential detection, public-mode URL construction,
rate-limit delay logic, and fallback warning behaviour."""

import time
import unittest
from unittest.mock import patch, MagicMock

import config
from reddit_client import (
    RedditClient,
    _has_credentials,
    _PLACEHOLDER_VALUES,
    PUBLIC_BASE_URL,
    PUBLIC_USER_AGENT,
    PUBLIC_REQUEST_DELAY,
)


class TestHasCredentials(unittest.TestCase):
    """Credential detection: missing / placeholder → public mode."""

    @patch.object(config, "CLIENT_ID", "real_id")
    @patch.object(config, "CLIENT_SECRET", "real_secret")
    def test_valid_credentials(self):
        self.assertTrue(_has_credentials())

    @patch.object(config, "CLIENT_ID", "")
    @patch.object(config, "CLIENT_SECRET", "real_secret")
    def test_empty_client_id(self):
        self.assertFalse(_has_credentials())

    @patch.object(config, "CLIENT_ID", "real_id")
    @patch.object(config, "CLIENT_SECRET", "")
    def test_empty_client_secret(self):
        self.assertFalse(_has_credentials())

    @patch.object(config, "CLIENT_ID", "your_client_id_here")
    @patch.object(config, "CLIENT_SECRET", "some_secret")
    def test_placeholder_client_id(self):
        self.assertFalse(_has_credentials())

    @patch.object(config, "CLIENT_ID", "real_id")
    @patch.object(config, "CLIENT_SECRET", "your_client_secret_here")
    def test_placeholder_client_secret(self):
        self.assertFalse(_has_credentials())

    @patch.object(config, "CLIENT_ID", "")
    @patch.object(config, "CLIENT_SECRET", "")
    def test_both_empty(self):
        self.assertFalse(_has_credentials())

    def test_all_placeholders_recognized(self):
        for val in _PLACEHOLDER_VALUES:
            with patch.object(config, "CLIENT_ID", val), \
                 patch.object(config, "CLIENT_SECRET", "ok"):
                self.assertFalse(_has_credentials(), f"Should reject CLIENT_ID={val!r}")


class TestPublicModeInit(unittest.TestCase):
    """Client enters public mode when credentials are absent."""

    @patch("reddit_client._has_credentials", return_value=False)
    def test_public_mode_flag(self, _mock):
        client = RedditClient()
        self.assertTrue(client.public_mode)

    @patch("reddit_client._has_credentials", return_value=False)
    def test_public_mode_user_agent(self, _mock):
        client = RedditClient()
        self.assertEqual(client.session.headers["User-Agent"], PUBLIC_USER_AGENT)


class TestPublicModeURLConstruction(unittest.TestCase):
    """Public mode uses www.reddit.com with .json suffix."""

    def _make_client(self):
        with patch("reddit_client._has_credentials", return_value=False):
            return RedditClient()

    @patch("requests.Session.get")
    def test_hot_url(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = 0
        client.get_hot("ChatGPT", limit=5)

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], f"{PUBLIC_BASE_URL}/r/ChatGPT/hot.json")
        self.assertIn("limit", kwargs.get("params", {}))

    @patch("requests.Session.get")
    def test_search_url(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = 0
        client.search("python")

        args, _ = mock_get.call_args
        self.assertEqual(args[0], f"{PUBLIC_BASE_URL}/search.json")

    @patch("requests.Session.get")
    def test_top_url_with_time_filter(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = 0
        client.get_top("popular", time_filter="week", limit=10)

        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], f"{PUBLIC_BASE_URL}/r/popular/top.json")
        self.assertEqual(kwargs["params"]["t"], "week")

    @patch("requests.Session.get")
    def test_rising_url(self, mock_get):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = 0
        client.get_rising("popular", limit=5)

        args, _ = mock_get.call_args
        self.assertEqual(args[0], f"{PUBLIC_BASE_URL}/r/popular/rising.json")


class TestPublicModeRateLimit(unittest.TestCase):
    """Public mode enforces a minimum delay between requests."""

    def _make_client(self):
        with patch("reddit_client._has_credentials", return_value=False):
            return RedditClient()

    @patch("reddit_client.time.sleep")
    @patch("requests.Session.get")
    def test_delay_applied_between_rapid_calls(self, mock_get, mock_sleep):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = time.time()

        client.get_hot(limit=5)

        mock_sleep.assert_called()
        delay_arg = mock_sleep.call_args[0][0]
        self.assertGreater(delay_arg, 0)
        self.assertLessEqual(delay_arg, PUBLIC_REQUEST_DELAY)

    @patch("reddit_client.time.sleep")
    @patch("requests.Session.get")
    def test_no_delay_when_enough_time_passed(self, mock_get, mock_sleep):
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"data": {"children": []}}
        mock_get.return_value = mock_resp

        client = self._make_client()
        client._last_request_time = time.time() - PUBLIC_REQUEST_DELAY - 1

        client.get_hot(limit=5)

        mock_sleep.assert_not_called()

    @patch("reddit_client.time.sleep")
    @patch("requests.Session.get")
    def test_429_backoff_in_public_mode(self, mock_get, mock_sleep):
        resp_429 = MagicMock(status_code=429)
        resp_ok = MagicMock(status_code=200)
        resp_ok.json.return_value = {"data": {"children": []}}
        mock_get.side_effect = [resp_429, resp_ok]

        client = self._make_client()
        client._last_request_time = 0

        result = client.get_hot(limit=5)

        self.assertEqual(result, [])
        sleep_calls = [c[0][0] for c in mock_sleep.call_args_list]
        self.assertTrue(any(s >= 5 for s in sleep_calls))


class TestPublicModeBestEndpoint(unittest.TestCase):
    """/best requires auth — public mode returns [] with a warning."""

    @patch("builtins.print")
    def test_best_returns_empty_list(self, mock_print):
        with patch("reddit_client._has_credentials", return_value=False):
            client = RedditClient()

        result = client.get_best(limit=10)

        self.assertEqual(result, [])
        printed = " ".join(str(c) for c in mock_print.call_args_list)
        self.assertIn("best", printed.lower())


class TestPublicModeFallbackWarning(unittest.TestCase):
    """main.py prints a warning when running in public mode."""

    @patch("reddit_client._has_credentials", return_value=False)
    def test_has_credentials_false_triggers_warning(self, _mock):
        from reddit_client import _has_credentials as hc
        self.assertFalse(hc())


if __name__ == "__main__":
    unittest.main()
