"""Scripted HTTP transports and clocks for deterministic consumer tests.

Script JSON (:func:`json_response`), Torn errors (:func:`torn_error`), network errors (:func:`network_error`),
fixture files (:func:`respond_fixture`) and text (:func:`text_response`), each with optional custom headers.
:class:`MockTransport` records requests without the key, counts :meth:`~MockTransport.remaining` steps and
asserts paths and query subsets. :class:`VirtualClock` advances instantly. :func:`mock_sdk` builds a client.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, cast

import httpx

from ._runtime_types import key_hint
from .runtime import JsonValue, RuntimeConfig

if TYPE_CHECKING:
    from .client import AsyncTornClient, TornClient

TEST_API_KEY = "torn-test-key-0001"
ResponseFactory: TypeAlias = Callable[[httpx.Request], httpx.Response]
ScriptStep: TypeAlias = httpx.Response | ResponseFactory


@dataclass(frozen=True)
class RecordedRequest:
    """One request as the mock saw it. The key is only kept as a hint, in every format."""

    method: str
    path: str
    query: tuple[tuple[str, str], ...]
    key_hint: str | None


class MockTransport(httpx.MockTransport):
    """Serve a response script with HTTPX in synchronous or asynchronous tests."""

    def __init__(self, script: Iterable[ScriptStep] = ()) -> None:
        self._script = deque(script)
        self._requests: list[RecordedRequest] = []
        self._lock = threading.Lock()
        super().__init__(self._respond)

    @property
    def requests(self) -> tuple[RecordedRequest, ...]:
        with self._lock:
            return tuple(self._requests)

    def enqueue(self, *steps: ScriptStep) -> None:
        with self._lock:
            self._script.extend(steps)

    def remaining(self) -> int:
        """The number of scripted responses not yet used."""
        with self._lock:
            return len(self._script)

    def _respond(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        key = auth.removeprefix("ApiKey ") if auth.startswith("ApiKey ") else ""

        def redact(value: str) -> str:
            return value.replace(key, "***") if key else value

        query = tuple(
            (redact(name), "***" if name.lower() == "key" else redact(value))
            for name, value in request.url.params.multi_items()
        )
        with self._lock:
            self._requests.append(
                RecordedRequest(
                    request.method,
                    redact(request.url.path),
                    query,
                    key_hint(key) if key else None,
                )
            )
            if not self._script:
                raise AssertionError("Unexpected HTTP request after the mock script was exhausted")
            step = self._script.popleft()
        return step(request) if callable(step) else step

    def expect_request(
        self,
        index: int,
        path: str,
        *,
        query: Mapping[str, str] | Iterable[tuple[str, str]] | None = None,
        method: str = "GET",
        key_hint: str | None = None,
    ) -> RecordedRequest:
        request = self.requests[index]
        assert request.method == method
        assert request.path == path
        if query is not None:
            expected = query.items() if isinstance(query, Mapping) else query
            assert sorted(request.query) == sorted(expected)
        if key_hint is not None:
            assert request.key_hint == key_hint
        return request

    def assert_request(self, index: int, path: str, *, method: str = "GET") -> RecordedRequest:
        """Assert the method and path of the ``index``-th request."""
        return self.expect_request(index, path, method=method)

    def assert_query(
        self, index: int, subset: Mapping[str, str] | Iterable[tuple[str, str]]
    ) -> RecordedRequest:
        """Assert the ``index``-th request's query contains every given name/value pair."""
        request = self.requests[index]
        expected = subset.items() if isinstance(subset, Mapping) else subset
        missing = [pair for pair in expected if pair not in request.query]
        assert not missing, f"query of request {index} lacks {missing}: {request.query}"
        return request

    def assert_done(self) -> None:
        with self._lock:
            assert not self._script, f"{len(self._script)} mock response(s) were never used"


class VirtualClock:
    """A clock whose sleeps advance time immediately."""

    def __init__(self, *, epoch: float = 1_700_000_000) -> None:
        self._epoch = epoch
        self._elapsed = 0.0
        self._sleeps: list[float] = []
        self._lock = threading.Lock()

    @property
    def sleeps(self) -> tuple[float, ...]:
        with self._lock:
            return tuple(self._sleeps)

    def monotonic(self) -> float:
        with self._lock:
            return self._elapsed

    def time(self) -> float:
        return self._epoch + self.monotonic()

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self._sleeps.append(seconds)
            self._elapsed += seconds

    def advance(self, seconds: float) -> None:
        """Move time forward without recording a sleep."""
        if seconds < 0:
            raise ValueError("A virtual clock cannot move backwards")
        with self._lock:
            self._elapsed += seconds

    def set(self, seconds: float) -> None:
        """Set the monotonic reading (seconds since the clock started); ``time()`` moves with it."""
        with self._lock:
            if seconds < self._elapsed:
                raise ValueError("A virtual clock cannot move backwards")
            self._elapsed = seconds


class AsyncVirtualClock:
    def __init__(self, *, epoch: float = 1_700_000_000) -> None:
        self._clock = VirtualClock(epoch=epoch)

    @property
    def sleeps(self) -> tuple[float, ...]:
        return self._clock.sleeps

    def monotonic(self) -> float:
        return self._clock.monotonic()

    def time(self) -> float:
        return self._clock.time()

    async def sleep(self, seconds: float) -> None:
        self._clock.sleep(seconds)

    def advance(self, seconds: float) -> None:
        self._clock.advance(seconds)

    def set(self, seconds: float) -> None:
        self._clock.set(seconds)


def json_response(
    payload: JsonValue, *, status: int = 200, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(status, json=payload, headers=headers)


def text_response(
    text: str, *, status: int = 200, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(status, text=text, headers=headers)


def torn_error(
    code: int, message: str = "Torn API error", *, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    return json_response({"error": {"code": code, "error": message}}, headers=headers)


def network_error(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("Scripted connection failure", request=request)


def load_fixture(path: str | Path) -> str:
    """Read a fixture file as text (UTF-8)."""
    return Path(path).read_text(encoding="utf-8")


def load_json_fixture(path: str | Path) -> JsonValue:
    """Read a JSON fixture file."""
    return cast(JsonValue, json.loads(load_fixture(path)))


def respond_fixture(
    path: str | Path, *, status: int = 200, headers: Mapping[str, str] | None = None
) -> httpx.Response:
    """A scripted response whose body is a fixture file (JSON when it parses, else text)."""
    text = load_fixture(path)
    try:
        payload = json.loads(text)
    except ValueError:
        return text_response(text, status=status, headers=headers)
    return json_response(payload, status=status, headers=headers)


def mock_sdk(
    script: Iterable[ScriptStep],
    *,
    api_key: str = TEST_API_KEY,
    clock: VirtualClock | None = None,
    config: RuntimeConfig | None = None,
) -> tuple[TornClient, MockTransport]:
    from .client import TornClient

    transport = MockTransport(script)
    client = TornClient(
        api_key,
        transport=transport,
        config=config or RuntimeConfig(jitter=False),
        clock=clock or VirtualClock(),
    )
    return client, transport


def mock_async_sdk(
    script: Iterable[ScriptStep],
    *,
    api_key: str = TEST_API_KEY,
    clock: AsyncVirtualClock | None = None,
    config: RuntimeConfig | None = None,
) -> tuple[AsyncTornClient, MockTransport]:
    from .client import AsyncTornClient

    transport = MockTransport(script)
    client = AsyncTornClient(
        api_key,
        transport=transport,
        config=config or RuntimeConfig(jitter=False),
        clock=clock or AsyncVirtualClock(),
    )
    return client, transport
