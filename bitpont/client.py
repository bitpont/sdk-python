"""Synchronous reads of public Bitpont market data."""

import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from email.message import Message
from http.client import HTTPException, HTTPResponse, IncompleteRead
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ._resources import PARAMETERS

_API = "https://www.bitpont.com/api/v1"
_MAX_BYTES = 2 * 1024 * 1024
# Public /resources page parameters use ASCII decimal numbers from 1 through 10000.
_PAGE = re.compile(r"[1-9][0-9]{0,3}|10000")


class BitpontError(Exception):
    """Base class for failures after a request has been validated."""


class TransportError(BitpontError):
    """The request or response stream failed. See __cause__ for details."""


class ResponseError(BitpontError):
    """A successful HTTP response could not be used as a Bitpont result."""


class APIError(BitpontError):
    """An HTTP error. Retry-After retains its original header format."""

    def __init__(self, status: int, body: dict[str, Any], headers: Message):
        self.status = status
        self.code = body.get("code")
        self.request_id = body.get("requestId") or headers.get("X-Request-ID")
        self.retry_after = headers.get("Retry-After")
        self.retryable = body.get("retryable")
        self.rate_limit_remaining = headers.get("RateLimit-Remaining")
        detail = body.get("detail") or body.get("error") or body.get("title")
        super().__init__(f"Bitpont HTTP {status}: {detail or self.code or 'request failed'}")


@dataclass(frozen=True)
class Pagination:
    """The parameter and opaque value needed to read the next page."""

    parameter: str
    next: str | int | None


@dataclass(frozen=True)
class ReadResult:
    """Market data with source, server and cache timestamps in Unix milliseconds."""

    resource: str
    state: str
    data: dict[str, Any]
    served_at_ms: int
    observed_at_ms: int | None
    cached_at_ms: int | None
    freshness: str
    pagination: Pagination | None
    request_id: str | None
    rate_limit_remaining: str | None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _finite_number(text: str) -> float:
    # Python's JSON decoder accepts NaN, Infinity and overflowing exponents by default.
    value = float(text)
    if not math.isfinite(value):
        raise ResponseError("Non-finite number in Bitpont response")
    return value


def _read_json(response: HTTPResponse | HTTPError) -> dict[str, Any]:
    raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ResponseError("Response exceeds the 2 MiB size limit")
    # A bounded HTTPResponse.read() can return early without raising IncompleteRead.
    remaining = getattr(response, "length", None)
    if remaining:
        raise IncompleteRead(raw, remaining)
    try:
        body = json.loads(raw.decode("utf-8"), parse_constant=_finite_number, parse_float=_finite_number)
    except (ValueError, RecursionError) as exc:
        raise ResponseError("Expected a UTF-8 JSON response") from exc
    if not isinstance(body, dict):
        raise ResponseError("Expected a JSON object")
    return body


def _pagination(resource: str, value: Any) -> Pagination | None:
    if value is None:
        return None
    if not isinstance(value, dict) or "next" not in value:
        raise ResponseError("Invalid pagination metadata")
    parameter = value.get("requestParameter")
    if parameter not in ("page", "cursor") or parameter not in PARAMETERS[resource]:
        raise ResponseError("Unexpected pagination parameter")
    token = value["next"]
    if token is not None and (type(token) not in (str, int) or token == ""):
        raise ResponseError("Invalid pagination token")
    if parameter == "page" and token is not None and not _PAGE.fullmatch(str(token)):
        raise ResponseError("Invalid next page number")
    return Pagination(parameter, token)


class BitpontClient:
    """A keyless client for public GET requests. No retries or local caching."""

    def __init__(self, *, timeout: float = 30.0):
        if not math.isfinite(timeout) or timeout <= 0 or isinstance(timeout, bool):
            raise ValueError("timeout must be a positive finite number of seconds")
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect())

    def _get(self, path: str) -> tuple[dict[str, Any], Message]:
        request = Request(
            _API + path,
            headers={
                "Accept": "application/json, application/problem+json",
                "User-Agent": "bitpont-sdk/0.1.1 (+https://github.com/bitpont/sdk-python)",
            },
        )
        try:
            try:
                response = self._opener.open(request, timeout=self._timeout)
            except HTTPError as exc:
                # Even a plain-text gateway error may carry a useful Retry-After.
                with exc:
                    try:
                        body = _read_json(exc)
                    except (ResponseError, HTTPException, OSError):
                        body = {}
                    raise APIError(exc.code, body, exc.headers) from exc
            with response:
                if response.status == 206:
                    raise ResponseError("Unexpected partial HTTP response")
                return _read_json(response), response.headers
        except (HTTPException, OSError) as exc:
            raise TransportError("Could not retrieve Bitpont data") from exc

    def resources(self) -> dict[str, Any]:
        """Return the public API catalogue, including its access and budget metadata."""
        body, _ = self._get("/resources")
        if not isinstance(body.get("resources"), list):
            raise ResponseError("Expected a resource catalogue")
        return body

    def read(self, resource: str, **params: str | int) -> ReadResult:
        """Request one page using Bitpont parameter names, e.g. kind='perp'."""
        if resource not in PARAMETERS:
            raise ValueError(f"Unsupported market resource: {resource}")
        for key, value in params.items():
            if key not in PARAMETERS[resource]:
                raise ValueError(f"Unsupported parameter for {resource}: {key}")
            if type(value) not in (str, int):
                raise TypeError(f"Use a string or integer for {key}")
        query = "?" + urlencode(params) if params else ""
        body, headers = self._get(f"/read/{resource}{query}")
        if body.get("resource") != resource or not isinstance(body.get("data"), dict):
            raise ResponseError(f"Expected data for {resource}")
        if body.get("state") not in ("available", "partial", "stale"):
            raise ResponseError("Missing or unknown read state")
        if body.get("freshness") not in ("observed", "unknown", "stale"):
            raise ResponseError("Missing or unknown source freshness")
        if type(body.get("servedAt")) is not int or "observedAt" not in body:
            raise ResponseError("Expected servedAt and observedAt timestamps")
        for field in ("observedAt", "cachedAt"):
            if body.get(field) is not None and type(body[field]) is not int:
                raise ResponseError(f"Invalid {field} timestamp")
        return ReadResult(
            resource=resource,
            state=body["state"],
            data=body["data"],
            served_at_ms=body["servedAt"],
            observed_at_ms=body["observedAt"],
            cached_at_ms=body.get("cachedAt"),
            freshness=body["freshness"],
            pagination=_pagination(resource, body.get("pagination")),
            request_id=body.get("requestId") or headers.get("X-Request-ID"),
            rate_limit_remaining=headers.get("RateLimit-Remaining"),
        )

    def pages(self, resource: str, *, max_pages: int, **params: str | int) -> Iterator[ReadResult]:
        """Yield up to max_pages, following only the API's declared continuation."""
        if type(max_pages) is not int or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        seen = set()
        for _ in range(max_pages):
            result = self.read(resource, **params)
            yield result
            page = result.pagination
            if page is None or page.next is None:
                return
            # The same page number can arrive either as an integer or as a string.
            current = params.get(page.parameter, 1 if page.parameter == "page" else "")
            seen.add(str(current))
            if str(page.next) in seen:
                raise ResponseError("Repeated pagination token")
            if page.parameter == "page" and _PAGE.fullmatch(str(current)) and int(page.next) < int(current):
                raise ResponseError("Pagination moved backward")
            params[page.parameter] = page.next
