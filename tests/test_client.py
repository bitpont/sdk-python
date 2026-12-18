import io
import json
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from bitpont import (
    APIError,
    BitpontClient,
    ResponseError,
    SUPPORTED_RESOURCES,
    TransportError,
)


class Reply(io.BytesIO):
    def __init__(self, value):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.headers = Message()
        self.headers["RateLimit-Remaining"] = "27"
        self.headers["X-Request-ID"] = "from-header"


def market(resource="gmx.markets", **overrides):
    return Reply({
        "resource": resource,
        "state": "available",
        "freshness": "observed",
        "observedAt": 1750000000000,
        "servedAt": 1750000000500,
        "data": {"markets": [{"id": "eth", "minPosition": "1000000000000000000000"}]},
        "pagination": None,
        **overrides,
    })


def directory(token):
    return market("hyperliquid.directory", data={"items": []},
                  pagination={"requestParameter": "page", "next": token})


class ClientTests(unittest.TestCase):
    def setUp(self):
        # Replace the transport before constructing the client. No network access.
        patcher = patch("bitpont.client.build_opener")
        self.addCleanup(patcher.stop)
        self.send = patcher.start().return_value.open
        self.client = BitpontClient(timeout=12)

    def test_read_preserves_source_cache_and_server_timestamps(self):
        self.send.return_value = market(cachedAt=1750000000100, requestId="from-body")
        result = self.client.read("gmx.markets")
        request = self.send.call_args.args[0]
        self.assertEqual(request.full_url, "https://www.bitpont.com/api/v1/read/gmx.markets")
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertFalse(request.has_header("Authorization"))
        self.assertEqual(self.send.call_args.kwargs["timeout"], 12)
        self.assertEqual(result.data["markets"][0]["minPosition"], "1000000000000000000000")
        self.assertEqual(result.observed_at_ms, 1750000000000)
        self.assertEqual(result.cached_at_ms, 1750000000100)
        self.assertEqual(result.served_at_ms, 1750000000500)
        self.assertEqual(result.rate_limit_remaining, "27")
        self.assertEqual(result.request_id, "from-body")

    def test_catalogue(self):
        payload = {"resources": [{"id": "gmx.markets"}], "freeAccess": {"perMinute": 30}}
        self.send.return_value = Reply(payload)
        self.assertEqual(self.client.resources(), payload)
        self.assertEqual(self.send.call_args.args[0].full_url, "https://www.bitpont.com/api/v1/resources")
        self.assertIn("gmx.markets", SUPPORTED_RESOURCES)
        self.assertNotIn("gmx.account", SUPPORTED_RESOURCES)

    def test_partial_and_stale_are_results(self):
        for state, freshness in (("partial", "unknown"), ("stale", "stale")):
            with self.subTest(state=state):
                self.send.return_value = market(state=state, freshness=freshness, observedAt=None)
                result = self.client.read("gmx.markets")
                self.assertEqual((result.state, result.freshness), (state, freshness))
                self.assertIsNone(result.observed_at_ms)
                self.assertIsNone(result.cached_at_ms)
                self.assertEqual(result.request_id, "from-header")

    def test_query_values_are_encoded_once(self):
        self.send.return_value = market("bridge.tokens")
        self.client.read("bridge.tokens", chainId="evm:1", q="a+b / € &c=1")
        parts = urlsplit(self.send.call_args.args[0].full_url)
        self.assertEqual(parts.path, "/api/v1/read/bridge.tokens")
        self.assertEqual(parse_qs(parts.query), {"chainId": ["evm:1"], "q": ["a+b / € &c=1"]})

    def test_rejects_bad_input_before_network(self):
        for resource in ("gmx.account", "../workspace", "gmx.markets?foo=1"):
            with self.assertRaises(ValueError):
                self.client.read(resource)
        with self.assertRaises(ValueError):
            self.client.read("gmx.markets", wallet="example")
        for value in (True, None, 1.5, ["x"]):
            with self.assertRaises(TypeError):
                self.client.read("site.search", q=value)
        for value in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                list(self.client.pages("site.search", max_pages=value))
        for timeout in (0, -1, True, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                BitpontClient(timeout=timeout)
        self.send.assert_not_called()

    def test_pages_are_lazy_bounded_and_keep_filters(self):
        self.send.side_effect = [directory(2), directory("3")]
        results = self.client.pages("hyperliquid.directory", max_pages=2, kind="perp", limit=3)
        self.send.assert_not_called()
        self.assertEqual(next(results).pagination.next, 2)
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(len(list(results)), 1)
        self.assertEqual(self.send.call_count, 2)
        query = urlsplit(self.send.call_args.args[0].full_url).query
        self.assertEqual(parse_qs(query), {"page": ["2"], "kind": ["perp"], "limit": ["3"]})

    def test_cursor_is_opaque_and_null_ends_iteration(self):
        self.send.side_effect = [
            market("pendle.markets", pagination={"requestParameter": "cursor", "next": "a+b=/"}),
            market("pendle.markets", pagination={"requestParameter": "cursor", "next": None}),
        ]
        pages = list(self.client.pages("pendle.markets", max_pages=5, network="ethereum"))
        self.assertEqual(len(pages), 2)
        query = urlsplit(self.send.call_args.args[0].full_url).query
        self.assertEqual(parse_qs(query), {"cursor": ["a+b=/"], "network": ["ethereum"]})

    def test_repeated_page_detected_even_as_string(self):
        self.send.side_effect = [directory(2), directory("1")]
        with self.assertRaisesRegex(ResponseError, "Repeated"):
            list(self.client.pages("hyperliquid.directory", max_pages=4))
        self.assertEqual(self.send.call_count, 2)

    def test_malformed_or_misrouted_response(self):
        for response in (
            Reply(b"invalid"), Reply([]), Reply(b"x" * (2 * 1024 * 1024 + 1)),
            market("bridge.networks"), market(state="unknown"), market(freshness=None),
            market(servedAt=False), market(observedAt="yesterday"), market(data=None),
            market(pagination={"requestParameter": "wallet", "next": "abc"}),
        ):
            self.send.return_value = response
            with self.assertRaises(ResponseError):
                self.client.read("gmx.markets")

    def test_rate_limit_is_not_retried(self):
        reply = Reply({"code": "RATE_LIMITED", "error": "Slow down", "retryable": True})
        reply.headers["Retry-After"] = "15"
        reply.headers.replace_header("RateLimit-Remaining", "0")
        self.send.side_effect = HTTPError("url", 429, "Too Many Requests", reply.headers, reply)
        with self.assertRaises(APIError) as caught:
            self.client.read("gmx.markets")
        error = caught.exception
        self.assertEqual((error.status, error.code), (429, "RATE_LIMITED"))
        self.assertEqual(error.request_id, "from-header")
        self.assertEqual(error.retry_after, "15")
        self.assertEqual(error.rate_limit_remaining, "0")
        self.assertTrue(error.retryable)
        self.send.assert_called_once()

    def test_problem_details_and_non_json_http_errors(self):
        for value in ({"detail": "Upstream unavailable"}, b"<html>proxy failure</html>"):
            reply = Reply(value)
            self.send.side_effect = HTTPError("url", 502, "Bad Gateway", reply.headers, reply)
            with self.assertRaises(APIError) as caught:
                self.client.resources()
            self.assertEqual(caught.exception.status, 502)
            self.assertIsNone(caught.exception.code)
            if isinstance(value, dict):
                self.assertIn(value["detail"], str(caught.exception))

    def test_transport_failure_preserves_cause(self):
        for error in (TimeoutError(), URLError("unavailable")):
            self.send.side_effect = error
            with self.assertRaises(TransportError) as caught:
                self.client.read("gmx.markets")
            self.assertIs(caught.exception.__cause__, error)


if __name__ == "__main__":
    unittest.main()
