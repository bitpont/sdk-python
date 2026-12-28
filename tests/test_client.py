import io
import json
import unittest
from contextlib import redirect_stdout
from email.message import Message
from http.client import HTTPResponse, IncompleteRead
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.response import addinfourl

from examples import gmx_markets, hyperliquid_directory
from examples.pendle_markets import list_markets
from examples.funding_discovery import inspect_funding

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
        self.status = 200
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


def pendle(address, observed, token, *, state="available", network="ethereum"):
    return market("pendle.markets", state=state, observedAt=observed,
                  data={"network": network, "markets": [{"address": address}]},
                  pagination={"requestParameter": "cursor", "next": token})


class HostedTransportTests(unittest.TestCase):
    @staticmethod
    def http_response(status, body, missing):
        # Exercise the real bounded HTTP reader without opening a socket.
        sock = Mock()
        headers = (f"HTTP/1.1 {status}\r\nContent-Length: {len(body) + missing}\r\n"
                   "X-Request-ID: from-header\r\nRetry-After: 15\r\n\r\n")
        sock.makefile.return_value = io.BytesIO(headers.encode() + body)
        response = HTTPResponse(sock)
        response.begin()
        return response

    @patch("urllib.request.HTTPSHandler.https_open")
    def test_valid_json_in_a_short_http_body_is_not_a_complete_read(self, send):
        body = market().getvalue()
        send.return_value = self.http_response("200 OK", body, missing=12)
        with self.assertRaises(TransportError) as caught:
            BitpontClient().read("gmx.markets")
        self.assertIsInstance(caught.exception.__cause__, IncompleteRead)
        send.assert_called_once()

        send.return_value = self.http_response("200 OK", body, missing=0)
        self.assertEqual(BitpontClient().read("gmx.markets").state, "available")

    @patch("urllib.request.HTTPSHandler.https_open")
    def test_short_error_body_preserves_status_and_headers_only(self, send):
        body = b'{"retryable":true,"requestId":"from-body"}'
        send.return_value = self.http_response("429 Too Many Requests", body, missing=1)
        with self.assertRaises(APIError) as caught:
            BitpontClient().resources()
        error = caught.exception
        self.assertEqual((error.status, error.request_id, error.retry_after), (429, "from-header", "15"))
        self.assertIsNone(error.retryable)
        send.assert_called_once()

    def test_redirects_stop_after_one_public_request(self):
        # Keep the actual urllib redirect policy, replacing only the HTTPS exchange.
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status), patch("urllib.request.getproxies", return_value={}), \
                    patch("urllib.request.HTTPSHandler.https_open") as send:
                url = "https://www.bitpont.com/api/v1/resources"
                headers = Message()
                headers["Location"] = "https://example.invalid/resources"
                reply = addinfourl(io.BytesIO(b""), headers, url, status)
                reply.msg = "Redirect"
                send.return_value = reply
                with self.assertRaises(APIError) as caught:
                    BitpontClient().resources()
                self.assertEqual(caught.exception.status, status)
                send.assert_called_once()
                self.assertEqual(send.call_args.args[0].full_url, url)


class ClientTests(unittest.TestCase):
    def setUp(self):
        # Replace the transport before constructing the client. No network access.
        patcher = patch("bitpont.client.build_opener")
        self.addCleanup(patcher.stop)
        self.send = patcher.start().return_value.open
        self.client = BitpontClient(timeout=12)

    def test_public_funding_reads_match_the_catalogue(self):
        for resource, params, query in [
            ("hyperliquid.routing", {}, ""),
            ("hyperliquid.withdrawal-cursor", {}, ""),
            ("options.funding", {}, ""),
            ("options.funding", {"currency": "ETH", "managerId": 1, "amount": "12.345600"},
             "?currency=ETH&managerId=1&amount=12.345600"),
        ]:
            with self.subTest(resource=resource, params=params):
                self.assertIn(resource, SUPPORTED_RESOURCES)
                self.send.return_value = market(resource)
                self.client.read(resource, **params)
                request = self.send.call_args.args[0]
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(request.full_url, "https://www.bitpont.com/api/v1/read/" + resource + query)
                self.assertIsNone(request.data)
                self.assertFalse(request.has_header("Authorization"))
        self.assertEqual(self.send.call_count, 4)

    def test_funding_discovery_rejects_wallet_fields_and_floats_locally(self):
        for resource in ("hyperliquid.routing", "hyperliquid.withdrawal-cursor", "options.funding"):
            for field in ("account", "wallet", "recipient", "signature"):
                with self.subTest(resource=resource, field=field), self.assertRaises(ValueError):
                    self.client.read(resource, **{field: "private"})
        with self.assertRaises(ValueError):
            self.client.read("options.funding", manager_id=1)
        with self.assertRaises(TypeError):
            self.client.read("options.funding", amount=12.3456)
        self.send.assert_not_called()

    def test_discovery_example_preserves_distinct_route_names_and_arbitrum_block(self):
        self.send.side_effect = [
            market("hyperliquid.routing", data={"depositRoute": "one", "withdrawalRoute": "two"}),
            market("hyperliquid.withdrawal-cursor", data={"chainId": 42161, "startBlock": 123}),
        ]
        routing = inspect_funding(self.client, "routing")
        self.assertEqual((routing["depositRoute"], routing["withdrawalRoute"]), ("one", "two"))
        cursor = inspect_funding(self.client, "cursor")
        self.assertEqual((cursor["chainId"], cursor["startBlock"]), (42161, 123))
        self.assertEqual(self.send.call_count, 2)

    def test_discovery_example_rejects_stale_or_incomplete_reads_and_wrong_chains(self):
        for fields in ({"state": "partial"}, {"state": "stale"}, {"freshness": "unknown"},
                       {"freshness": "stale"}, {"observedAt": None}, {"observedAt": 0}):
            self.send.return_value = market("hyperliquid.routing", **fields,
                                            data={"depositRoute": "one", "withdrawalRoute": "two"})
            with self.subTest(fields=fields), self.assertRaises(ResponseError):
                inspect_funding(self.client, "routing")
        for chain, block in ((1, 123), (42161, -1), (42161, True), (42161, "123")):
            self.send.return_value = market("hyperliquid.withdrawal-cursor",
                                            data={"chainId": chain, "startBlock": block})
            with self.subTest(chain=chain, block=block), self.assertRaises(ResponseError):
                inspect_funding(self.client, "cursor")
        self.send.return_value = market("hyperliquid.routing", data={"depositRoute": "one"})
        with self.assertRaises(ResponseError):
            inspect_funding(self.client, "routing")

    def test_options_example_checks_collateral_identity_and_preserves_a_negative_result(self):
        manager = {"managerId": 1, "underlyings": ["ETH"], "meetsMinimum": False}
        data = {"state": "available", "network": "ethereum", "chainId": 1, "token": "USDC",
                "tokenAddress": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", "decimals": 6,
                "amountAtomic": "12345600", "managers": [manager]}
        self.send.return_value = market("options.funding", data=data)
        self.assertIs(inspect_funding(self.client, "options")["meetsMinimum"], False)
        for changes in ({"network": "base"}, {"chainId": 10}, {"tokenAddress": "0x" + "0" * 40},
                        {"decimals": 18}, {"amountAtomic": "12345601"}, {"state": "unavailable"},
                        {"managers": []}, {"managers": [{**manager, "managerId": True}]},
                        {"managers": [{**manager, "underlyings": ["BTC"]}]},
                        {"managers": [{**manager, "meetsMinimum": None}]}):
            self.send.return_value = market("options.funding", data={**data, **changes})
            with self.subTest(changes=changes), self.assertRaises(ResponseError):
                inspect_funding(self.client, "options")

    def test_market_kind_omitted_blank_or_selected(self):
        base = "https://www.bitpont.com/api/v1/read/hyperliquid.markets"
        # Inspect the request only. An encoded blank need not be a valid API choice.
        for params, suffix in [({}, ""), ({"kind": ""}, "?kind="),
                               ({"kind": "spot"}, "?kind=spot"), ({"kind": "perp"}, "?kind=perp")]:
            with self.subTest(params=params):
                self.send.return_value = market("hyperliquid.markets")
                self.client.read("hyperliquid.markets", **params)
                self.assertEqual(self.send.call_args.args[0].full_url, base + suffix)
        with self.assertRaises(TypeError):
            self.client.read("hyperliquid.markets", kind=None)
        self.assertEqual(self.send.call_count, 4)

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

    def test_gmx_example_skips_unavailable_markets_with_or_without_an_address(self):
        address = "0x" + "1" * 40
        self.send.return_value = market(data={"network": "arbitrum", "markets": [
            {"available": True, "symbol": "ETH/USD", "address": address},
            {"available": False, "symbol": "INACTIVE", "address": "0x" + "2" * 40},
            {"available": False, "symbol": "MISSING"},
        ]})
        with redirect_stdout(io.StringIO()) as output:
            gmx_markets.main()
        self.assertIn(f"arbitrum ETH/USD {address}", output.getvalue())
        self.assertNotIn("INACTIVE", output.getvalue())
        self.assertNotIn("MISSING", output.getvalue())
        self.send.assert_called_once()

    def test_gmx_example_rejects_a_malformed_available_row_before_listing(self):
        self.send.return_value = market(data={"network": "arbitrum", "markets": [
            {"available": True, "symbol": "ETH/USD", "address": "0x" + "a" * 40},
            {"available": True, "symbol": "BROKEN"},
        ]})
        with redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(SystemExit, "GMX market identity"):
                gmx_markets.main()
        self.assertNotIn("ETH/USD", output.getvalue())
        self.send.assert_called_once()

    def test_gmx_example_ignores_stale_data_even_if_available(self):
        self.send.return_value = market(freshness="stale", data={"network": "arbitrum", "markets": [
            {"available": True, "symbol": "OLD", "address": "0x" + "1" * 40},
        ]})
        with redirect_stdout(io.StringIO()) as output:
            gmx_markets.main()
        self.assertNotIn("OLD", output.getvalue())
        self.assertIn("stale", output.getvalue())
        self.send.assert_called_once()

    def test_hyperliquid_example_stops_before_following_a_stale_page(self):
        self.send.side_effect = [
            market("hyperliquid.directory", freshness="stale",
                   data={"items": [{"market": "OLD", "label": "OLD"}]},
                   pagination={"requestParameter": "page", "next": 2}),
            directory(None),
        ]
        with redirect_stdout(io.StringIO()) as output:
            hyperliquid_directory.main()
        self.assertNotIn("OLD", output.getvalue())
        self.assertIn("stale", output.getvalue())
        self.send.assert_called_once()

    def test_pendle_example_bounds_pages_and_preserves_filters_and_times(self):
        first, second = "0x" + "1" * 40, "0x" + "2" * 40
        self.send.side_effect = [
            pendle(first, 1735689600000, "25"),
            pendle(second, 1735689660000, "50"),
        ]
        with redirect_stdout(io.StringIO()) as output:
            list_markets(self.client)
        self.assertEqual(self.send.call_count, 2)
        for call, extra in zip(self.send.call_args_list, [{}, {"cursor": ["25"]}]):
            url = urlsplit(call.args[0].full_url)
            self.assertEqual(url.path, "/api/v1/read/pendle.markets")
            self.assertEqual(parse_qs(url.query), {"network": ["ethereum"], "expired": ["0"], **extra})
        self.assertEqual(output.getvalue().splitlines(), [
            f"ethereum | {first} | observed 1735689600000 ms",
            f"ethereum | {second} | observed 1735689660000 ms",
        ])

    def test_pendle_example_stops_at_last_cursor_and_labels_unknown_time(self):
        self.send.return_value = pendle("0x" + "a" * 40, None, None)
        with redirect_stdout(io.StringIO()) as output:
            list_markets(self.client)
        self.assertIn("observed unknown", output.getvalue())
        self.send.assert_called_once()

    def test_pendle_example_skips_incomplete_pages_and_stops(self):
        address = "0x" + "b" * 40
        for state in ("partial", "stale"):
            with self.subTest(state=state), redirect_stdout(io.StringIO()) as output:
                self.send.reset_mock()
                self.send.return_value = pendle(address, None, "25", state=state)
                list_markets(self.client)
                self.assertIn(state, output.getvalue())
                self.assertNotIn(address, output.getvalue())
                self.send.assert_called_once()

    def test_pendle_example_skips_stale_observations_even_if_available(self):
        self.send.return_value = market(
            "pendle.markets", freshness="stale",
            data={"network": "ethereum", "markets": [{"address": "0x" + "1" * 40}]},
            pagination={"requestParameter": "cursor", "next": "25"},
        )
        with redirect_stdout(io.StringIO()) as output:
            list_markets(self.client)
        self.assertIn("stale", output.getvalue())
        self.assertNotIn("0x", output.getvalue())
        self.send.assert_called_once()

    def test_pendle_example_rejects_bad_identity(self):
        for page in (pendle("0x1", None, None),
                     pendle("0x" + "1" * 40, None, None, network="base")):
            self.send.return_value = page
            with self.assertRaises(ResponseError):
                list_markets(self.client)

    def test_invalid_page_cannot_trigger_another_request(self):
        for token in (0, -1, 10001, "0", "02", "10001", " 2", "2\n", "٢", "abc", 2.0, False):
            with self.subTest(token=token):
                self.send.reset_mock()
                self.send.side_effect = [directory(token), directory(None)]
                with self.assertRaises(ResponseError):
                    list(self.client.pages("hyperliquid.directory", max_pages=2))
                self.send.assert_called_once()

    def test_page_cannot_move_behind_explicit_start(self):
        self.send.side_effect = [directory("8"), directory(None)]
        with self.assertRaisesRegex(ResponseError, "backward"):
            list(self.client.pages("hyperliquid.directory", page="10", max_pages=3))
        self.send.assert_called_once()

    def test_upper_page_boundary_is_valid_as_number_or_string(self):
        for token in (10000, "10000"):
            with self.subTest(token=token):
                self.send.reset_mock()
                self.send.side_effect = [directory(token), directory(None)]
                pages = list(self.client.pages("hyperliquid.directory", page=9999, max_pages=2))
                self.assertEqual(len(pages), 2)
                self.assertEqual(pages[0].pagination.next, token)
                self.assertEqual(parse_qs(urlsplit(self.send.call_args.args[0].full_url).query),
                                 {"page": ["10000"]})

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

    def test_unsolicited_partial_http_content_cannot_appear_available(self):
        self.send.return_value = market()
        self.send.return_value.status = 206
        with self.assertRaisesRegex(ResponseError, "partial HTTP"):
            self.client.read("gmx.markets")
        self.send.assert_called_once()

    def test_nonfinite_market_values_are_not_returned(self):
        for number in (b"NaN", b"Infinity", b"-Infinity", b"1e400"):
            with self.subTest(number=number):
                raw = market(data={"value": "number"}).getvalue().replace(b'"number"', number)
                self.send.return_value = Reply(raw)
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
