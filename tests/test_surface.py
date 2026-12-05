"""Public developer surface: env config, redaction, access lookup, errors, hooks, test kit, pagers."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from dataclasses import asdict
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from torn_sdk import (
    V1_CATALOG,
    AccessError,
    ApiError,
    AsyncTornClient,
    CancelledError,
    DecodeError,
    HttpError,
    NoUsableKeysError,
    TimeoutError,
    TornClient,
    TransportError,
    ValidationError,
    access_level,
    helpers,
    models,
    operation_for_path,
    operations,
    plan_selections,
    required_access,
    selections,
)
from torn_sdk.runtime import (
    Hooks,
    Key,
    MemoryCache,
    Request,
    RequestOptions,
    RequestTrace,
    Runtime,
    RuntimeConfig,
)
from torn_sdk.testing import (
    MockTransport,
    VirtualClock,
    json_response,
    load_fixture,
    load_json_fixture,
    mock_async_sdk,
    mock_sdk,
    respond_fixture,
    torn_error,
)

SECRET = "SURFACE-SECRET-KEY-9876"
PROXY = "http://proxyuser:proxypass@proxy.example.test:8080"
_BAR = {"current": 1, "maximum": 150, "increment": 5, "interval": 600, "tick_time": 10, "full_time": 0}
BARS = {"bars": {"energy": _BAR, "nerve": _BAR, "happy": _BAR, "life": _BAR, "chain": None}}
TIMESTAMP = {"timestamp": 42}


def _client(script: list[httpx.Response], **kwargs: object) -> tuple[TornClient, MockTransport]:
    transport = MockTransport(script)
    clock = kwargs.pop("clock", None) or VirtualClock()
    config = kwargs.pop("config", None) or RuntimeConfig(jitter=False)
    return TornClient(SECRET, transport=transport, clock=clock, config=config, **kwargs), transport  # type: ignore[arg-type]


# Renamed-selection aliases (async side; sync is in test_spec) -------------------------------------


def test_async_renamed_selection_aliases_send_the_new_name() -> None:
    async def run() -> None:
        sdk, mock = mock_async_sdk([json_response({"dirtybombs": []}), json_response({"itemmods": []})])
        async with sdk:
            assert await sdk.faction().dirtbombs_raw() == {"dirtybombs": []}
            await sdk.user().itemmod_raw()
        mock.assert_query(0, {"selections": "dirtybombs"})
        mock.assert_query(1, {"selections": "itemmods"})

    asyncio.run(run())


# Client-wide decode mode --------------------------------------------------------------------------


def test_client_wide_strict_mode_applies_on_every_call_path() -> None:
    extra = {"timestamp": 1, "future": True}
    page = {"itemhistory": [{"timestamp": 1, "price": 1, "circulation": 1, "future": 1}],
            "_metadata": {"links": {"next": None, "prev": None}}}
    sdk, _ = _client(
        [json_response(extra)] * 4 + [json_response(page)],
        config=RuntimeConfig(jitter=False, validation="strict"),
    )
    with sdk:
        assert sdk.strict
        with pytest.raises(DecodeError):
            sdk.get_torn_timestamp()
        with pytest.raises(DecodeError):
            sdk.torn().timestamp()
        with pytest.raises(DecodeError):
            sdk.raw_typed("/torn/timestamp", models.TimestampResponse)
        with pytest.raises(DecodeError):
            sdk.get_torn_generic(operations.GetTornGenericParams(selections=["timestamp"]))
        with pytest.raises(DecodeError):
            list(sdk.get_market_item_history_items(operations.GetMarketItemHistoryParams(id=1)))
        sdk.strict = False
        assert not sdk.strict


def test_env_validation_dotenv_blank_values_and_config_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        "# comment\nexport TORN_API_KEY='from-dotenv-key-0001'\nTORN_VALIDATION=strict\n"
        "TORN_MAX_ATTEMPTS=2\nTORN_HTTP_TIMEOUT_SECS= \n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    for name in ("TORN_API_KEY", "TORN_API_KEYS", "TORN_VALIDATION", "TORN_MAX_ATTEMPTS", "TORN_HTTP_TIMEOUT_SECS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TORN_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("TORN_RATE_LIMIT_PER_KEY_PER_MIN", "")
    base = RuntimeConfig(jitter=False, max_delay=1.0)
    with TornClient.from_env(config=base) as sdk:
        assert sdk.strict
        assert sdk.config.max_attempts == 3  # process environment wins over .env
        assert sdk.config.timeout == RuntimeConfig().timeout  # blank value = unset
        assert sdk.config.key_per_minute == 100
        assert sdk.config.max_delay == 1.0 and not sdk.config.jitter  # explicit config merged, not dropped
        assert sdk.key_states()[0].hint == "***0001"
    with pytest.raises(ValidationError, match="TORN_MAX_IN_FLIGHT"):
        Runtime.from_env(environ={"TORN_API_KEY": "abc12345", "TORN_MAX_IN_FLIGHT": "many"})
    with pytest.raises(ValidationError, match="TORN_VALIDATION"):
        Runtime.from_env(environ={"TORN_API_KEY": "abc12345", "TORN_VALIDATION": "lenient"})
    with pytest.raises(ValidationError, match="TORN_API_KEYS"):
        Runtime.from_env(environ={"TORN_API_KEYS": "good-key-1,bad key"})
    with Runtime.from_env(environ={"TORN_API_KEYS": "", "TORN_API_KEY": "single-key-0002"}) as runtime:
        assert runtime.key_states()[0].hint == "***0002"


# Proxies and key redaction ------------------------------------------------------------------------


def test_no_proxy_configuration_exists() -> None:
    """Torn does not allow proxies; the runtime takes no proxy settings and ignores TORN_PROXY_URL."""
    with pytest.raises(TypeError):
        Runtime(SECRET, proxy_url=PROXY)  # type: ignore[call-arg]
    runtime = Runtime.from_env(environ={"TORN_API_KEY": SECRET, "TORN_PROXY_URL": PROXY}, dotenv=False)
    try:
        assert "proxy" not in repr(runtime).lower()
        assert all(not client._mounts for client in runtime._clients.values())
    finally:
        runtime.close()


def test_keys_never_leak_through_repr_str_or_asdict() -> None:
    options = RequestOptions(api_key=SECRET)
    request = Request(f"/v2/user?key={SECRET}&comment=x", [("Key", SECRET)])
    assert request.key is not None and request.key._reveal() == SECRET
    assert "key" not in request.path.lower().split("?", 1)[1]
    values = (options, request, Key(SECRET), RuntimeConfig())
    for value in values:
        for text in (repr(value), str(value), format(value)):
            assert SECRET not in text
    for value in (options, request):
        assert SECRET not in json.dumps(asdict(value), default=repr)
    plan = plan_selections("user", ["profile"], query={"key": SECRET})
    assert SECRET not in json.dumps(asdict(plan), default=repr)


def test_proxy_userinfo_and_keys_are_scrubbed_from_transport_errors() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {PROXY} with {SECRET}", request=request)

    sdk, _ = _client([fail], config=RuntimeConfig(jitter=False, max_attempts=1))
    with sdk, pytest.raises(TransportError) as caught:
        sdk.raw_get("/user", {"selections": "profile"})
    for text in (str(caught.value), repr(caught.value.__cause__)):
        assert "proxypass" not in text and SECRET not in text
    assert sdk.redact(f"see {PROXY}") == "see http://***@proxy.example.test:8080"


# Access lookup ------------------------------------------------------------------------------------


def test_access_lookup_by_id_path_and_selections() -> None:
    assert access_level("getMyGym") == "minimal"
    found = operation_for_path("/v2/market/206/itemhistory?limit=5")
    assert found is not None and found.id == "getMarketItemHistory"
    assert found.paginated and found.stability in {"Stable", "Unstable", "Unknown"}
    bazaar = operation_for_path("/user/bazaar")
    assert bazaar is not None and bazaar.id == "getMyBazaar"
    assert operation_for_path("/v2/user").id == "getUserGeneric"  # type: ignore[union-attr]
    assert operation_for_path("/v2/unknown") is None
    assert required_access("user", ["profile", "gym"]) == "minimal"
    assert required_access("user", ["futureselection", "gym"]) == "minimal"  # unknown never disables
    assert required_access("user", ["futureselection"]) is None
    assert V1_CATALOG.contains("faction", "armorynews") and len(V1_CATALOG) == 184


# Error kinds, hooks, key states -------------------------------------------------------------------


def test_every_error_exposes_its_cross_sdk_kind() -> None:
    kinds = {
        ApiError(2, "x"): "api", HttpError(503): "http", TransportError(RuntimeError("x")): "transport",
        DecodeError("op", "$", "int"): "decode", ValidationError("x"): "validation",
        AccessError("op", "full"): "validation", NoUsableKeysError(): "no_usable_keys",
        TimeoutError("x"): "timeout", CancelledError("x"): "cancelled",
    }
    assert {error.kind for error in kinds} == set(kinds.values())
    for error, kind in kinds.items():
        assert error.kind == kind


def test_hook_payloads_are_one_based_and_carry_error_codes() -> None:
    events: list[tuple[str, RequestTrace]] = []
    hooks = Hooks(
        on_request=lambda trace: events.append(("request", trace)),
        on_response=lambda trace: events.append(("response", trace)),
        on_retry=lambda trace, error, delay: events.append(("retry", trace)),
        on_error=lambda trace, error: events.append(("error", trace)),
    )
    sdk, _ = _client(
        [torn_error(17), json_response(TIMESTAMP), torn_error(9)],
        hooks=hooks, cache=MemoryCache(),
    )
    with sdk:
        sdk.raw_get("/torn/timestamp", options=RequestOptions(no_cache=True))
        with pytest.raises(ApiError):
            sdk.raw_get("/torn/bars")
    assert all(trace.attempt >= 1 for _, trace in events)
    assert [(name, trace.attempt, trace.error_code) for name, trace in events] == [
        ("request", 1, None), ("response", 1, 17), ("retry", 1, 17),
        ("request", 2, None), ("response", 2, None),
        ("request", 1, None), ("response", 1, 9), ("error", 1, 9),
    ]


def test_cached_hit_attempt_is_one_based() -> None:
    traces: list[RequestTrace] = []
    sdk, _ = _client([json_response(TIMESTAMP)], hooks=Hooks(on_response=traces.append), cache=MemoryCache())
    with sdk:
        sdk.raw_get("/torn/timestamp")
        sdk.raw_get("/torn/timestamp")
    assert [(trace.attempt, trace.cached) for trace in traces] == [(1, False), (1, True)]


def test_key_states_report_index_hint_state_budget_access_and_owner() -> None:
    sdk, _ = _client([json_response(TIMESTAMP)], keys=[Key("second-key-0002", owner=7, access="limited")])
    with sdk:
        sdk.raw_get("/torn/timestamp")
        states = sdk.key_states()
    assert [(state.index, state.hint, state.state, state.access, state.owner) for state in states] == [
        (0, "***9876", "healthy", None, None), (1, "***0002", "healthy", "limited", 7),
    ]
    assert states[0].remaining == 99 and states[1].remaining == 100


# Test kit -----------------------------------------------------------------------------------------


def test_test_kit_scripts_fixtures_headers_and_clock(tmp_path: Path) -> None:
    fixture = tmp_path / "timestamp.json"
    fixture.write_text(json.dumps(TIMESTAMP), encoding="utf-8")
    assert load_fixture(fixture) == json.dumps(TIMESTAMP)
    assert load_json_fixture(fixture) == TIMESTAMP
    clock = VirtualClock()
    clock.advance(5)
    clock.set(10)
    assert clock.monotonic() == 10 and clock.sleeps == ()
    with pytest.raises(ValueError):
        clock.set(1)
    sdk, mock = mock_sdk(
        [torn_error(5, headers={"Retry-After": "1"}), respond_fixture(fixture, headers={"X-Test": "1"})],
        clock=clock,
    )
    assert mock.remaining() == 2
    with sdk:
        assert sdk.raw_get("/torn/timestamp", {"comment": "kit"}) == TIMESTAMP
    assert mock.remaining() == 0
    mock.assert_request(1, "/v2/torn/timestamp")
    mock.assert_query(1, {"comment": "kit"})
    with pytest.raises(AssertionError):
        mock.assert_query(1, {"comment": "other"})
    for record in mock.requests:
        assert "torn-test-key-0001" not in json.dumps(asdict(record)) + repr(record)


# Helpers ------------------------------------------------------------------------------------------


def test_time_helpers_cover_epoch_negative_now_and_midnight() -> None:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert helpers.from_torn_timestamp(0) == epoch
    assert helpers.from_torn_timestamp(-86400) == epoch - timedelta(days=1)
    assert helpers.to_torn_timestamp(epoch - timedelta(seconds=5)) == -5
    before = int(time.time())
    assert before - 1 <= helpers.tct_timestamp() <= before + 2
    assert helpers.tct_now().tzinfo is not None
    instant = datetime(2026, 11, 29, 23, 59, 59, tzinfo=timezone.utc)
    assert helpers.format_tct_datetime(instant) == "23:59:59 - 29/11/26"
    assert helpers.next_tct_midnight(instant) == datetime(2026, 11, 30, tzinfo=timezone.utc)
    assert helpers.ms_until_tct_midnight(instant) == 1000


# Generic pagers and per-selection generic decode --------------------------------------------------


def test_generic_operations_decode_one_envelope_per_selection() -> None:
    body = {**BARS, **TIMESTAMP, "future": {"x": 1}}
    sdk, mock = _client([json_response(body)])
    with sdk:
        result = sdk.get_user_generic(operations.GetUserGenericParams(selections=["bars", "timestamp", "future"]))
    # One merged envelope with an optional typed field per selection.
    assert isinstance(result, models.GetUserGenericResponse)
    assert result.bars is not None and result.bars.energy.current == 1
    assert result.timestamp == 42
    assert result.profile is None
    assert result.model_extra == {"future": {"x": 1}}
    mock.assert_query(0, {"selections": "bars,timestamp,future"})


def test_every_links_bearing_generic_operation_has_a_pager() -> None:
    from torn_sdk import OPERATIONS

    generic = [op for op in OPERATIONS.values() if op.generic and op.paginated]
    assert len(generic) == 7
    for op in generic:
        name = "".join("_" + c.lower() if c.isupper() else c for c in op.id)
        assert callable(getattr(TornClient, f"{name}_pages"))
        assert callable(getattr(AsyncTornClient, f"{name}_pages"))
    first = {**TIMESTAMP, "_metadata": {"links": {"next": "https://api.torn.com/v2/user?offset=1", "prev": None}}}
    sdk, mock = _client([json_response(first), json_response({**TIMESTAMP, "_metadata": {"links": {}}})])
    with sdk:
        pages = list(sdk.get_user_generic_pages(operations.GetUserGenericParams(selections=["timestamp"])))
    assert [page.timestamp for page in pages] == [42, 42]
    mock.assert_query(1, {"offset": "1"})


def test_raw_items_use_the_spec_known_list_field() -> None:
    page = {"decoy": [1, 2], "itemhistory": [{"timestamp": 1}], "_metadata": {"links": {"next": None}}}
    sdk, _ = _client([json_response(page)])
    with sdk:
        assert list(sdk.raw_items("/market/206/itemhistory")) == [{"timestamp": 1}]


# Batch results ------------------------------------------------------------------------------------


def test_batch_failure_list_and_field_access() -> None:
    sdk, _ = _client([torn_error(4), torn_error(7), json_response(BARS)])
    with sdk:
        result = sdk.user().batch(selections.user.basic, selections.user.bars)
    assert [(failure.selection, failure.kind, int(failure.error.code or 0)) for failure in result.failures] == [
        ("basic", "api", 7)
    ]
    assert result.field("bars") == BARS
    assert result.decode_field("bars", models.UserBarsResponse).bars.energy.maximum == 150
    with pytest.raises(ApiError):
        result.field("basic")


# Facades accept unknown selection names -----------------------------------------------------------


def test_typed_selection_accepts_unknown_names_on_every_facade() -> None:
    script = [json_response(TIMESTAMP) for _ in range(9)]
    sdk, mock = _client(script)
    with sdk:
        for resource in ("company", "faction", "forum", "key", "market", "property", "racing", "torn", "user"):
            facade = getattr(sdk, resource)()
            assert facade.typed_selection("futurestamp", models.TimestampResponse).timestamp == 42
    assert all(dict(record.query)["selections"] == "futurestamp" for record in mock.requests)


# legacy= parameter --------------------------------------------------------------------------------


def test_legacy_parameter_is_sent_on_generic_calls() -> None:
    plan = plan_selections("user", ["bars", "timestamp"], legacy=["bars"])
    assert dict(plan.calls[0].query)["legacy"] == "bars"
    assert all(dict(child.query)["legacy"] == "bars" for child in plan.calls[0].split)
    with pytest.raises(ValidationError, match="legacy"):
        plan_selections("racing", ["timestamp"], legacy=["timestamp"])
    sdk, mock = _client([json_response(BARS)])
    with sdk:
        sdk.user().bars(legacy=["bars"])
    mock.assert_query(0, {"legacy": "bars", "selections": "bars"})


# Reroute from typed and raw public calls ----------------------------------------------------------


def test_reroute_on_code_22_from_typed_exact_and_raw_calls() -> None:
    bazaar = {"bazaar": []}
    sdk, mock = _client([
        torn_error(22), json_response(bazaar),
        torn_error(22), json_response(TIMESTAMP),
        torn_error(23), json_response(TIMESTAMP),
    ])
    with sdk:
        sdk.raw_get("/user/bazaar")
        sdk.raw_get("/user", {"selections": "timestamp", "id": 5})
        assert sdk.raw_get("/user/5", {"selections": "timestamp"}, version="v1") == TIMESTAMP
    assert [record.path for record in mock.requests] == [
        "/v2/user/bazaar", "/user/", "/v2/user", "/user/5", "/user/5", "/v2/user",
    ]
    mock.assert_query(1, {"selections": "bazaar"})
    mock.assert_query(5, {"id": "5", "selections": "timestamp"})


def test_reroute_on_code_22_from_typed_exact_operation_sync_and_async() -> None:
    profile = {"profile": {"id": 1}}
    sdk, mock = _client([torn_error(22), json_response(profile)])
    with sdk, pytest.raises(DecodeError):
        sdk.get_user_profile(operations.GetUserProfileParams(id=9))  # v1 shape, rerouted once
    assert [record.path for record in mock.requests] == ["/v2/user/9/profile", "/user/9"]
    mock.assert_query(1, {"selections": "profile"})

    async def run() -> None:
        client, transport = mock_async_sdk([torn_error(22), json_response({"timestamp": 3})])
        async with client:
            assert (await client.raw_get("/torn/timestamp")) == {"timestamp": 3}
        assert [record.path for record in transport.requests] == ["/v2/torn/timestamp", "/torn/"]

    asyncio.run(run())


# Bounded blocking reads and async permits ---------------------------------------------------------


class _StallingStream(httpx.SyncByteStream):
    def __init__(self) -> None:
        import threading

        self.closed = threading.Event()

    def __iter__(self) -> Iterator[bytes]:
        yield b'{"timestamp":'
        self.closed.wait(5)
        yield b"1}"

    def close(self) -> None:
        self.closed.set()


def test_sync_attempt_is_bounded_by_its_timeout_even_while_reading() -> None:
    def stall(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_StallingStream())

    started = time.monotonic()
    with Runtime(SECRET, transport=httpx.MockTransport(stall), config=RuntimeConfig(max_attempts=1)) as runtime:
        with pytest.raises(TimeoutError) as caught:
            runtime.request(Request("/v2/torn/timestamp"), options=RequestOptions(timeout=0.3))
    assert time.monotonic() - started < 3
    assert caught.value.retryable


def test_async_permit_wait_does_not_consume_the_attempt_timeout() -> None:
    async def run() -> None:
        async def slow(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.3)
            return httpx.Response(200, json=TIMESTAMP)

        config = RuntimeConfig(max_concurrency=1, max_attempts=1)
        async with AsyncTornClient(SECRET, transport=httpx.MockTransport(slow), config=config) as client:
            options = RequestOptions(timeout=0.5, no_cache=True)
            results = await asyncio.gather(
                client.raw_get("/torn/timestamp", options=options),
                client.raw_get("/torn/timestamp", options=options),
            )
        assert results == [TIMESTAMP, TIMESTAMP]

    asyncio.run(run())


# Owner detection retries --------------------------------------------------------------------------


def test_failed_owner_detection_is_retried_later() -> None:
    clock = VirtualClock()
    info = {"info": {"access": {"type": "Limited Access"}, "user": {"id": 77}}}
    sdk, mock = _client(
        [httpx.Response(500), json_response(TIMESTAMP), json_response(TIMESTAMP),
         json_response(info), json_response(TIMESTAMP)],
        clock=clock, detect_key_owners=True, config=RuntimeConfig(jitter=False, max_attempts=1),
    )
    with sdk:
        sdk.raw_get("/torn/timestamp", options=RequestOptions(no_cache=True))
        sdk.raw_get("/torn/timestamp", options=RequestOptions(no_cache=True))
        assert sdk.key_states()[0].owner is None
        clock.advance(61)
        sdk.raw_get("/torn/timestamp", options=RequestOptions(no_cache=True))
        assert sdk.key_states()[0].owner == 77
    assert [record.path for record in mock.requests] == [
        "/v2/key/info", "/v2/torn/timestamp", "/v2/torn/timestamp", "/v2/key/info", "/v2/torn/timestamp",
    ]


# Cache --------------------------------------------------------------------------------------------


def test_cache_is_owner_scoped_and_uses_the_29_second_fallback() -> None:
    assert RuntimeConfig().cache_ttl == 29.0
    clock = VirtualClock()
    sends: list[str] = []

    def send(request: httpx.Request) -> httpx.Response:
        sends.append(request.headers["Authorization"][-4:])
        return httpx.Response(200, json={"send": len(sends)})

    cache = MemoryCache(clock=clock.monotonic)
    same_owner = [Key("owner-a-key-0001", owner=1), Key("owner-a-key-0002", owner=1)]
    with Runtime(keys=same_owner, transport=httpx.MockTransport(send), cache=cache, clock=clock) as runtime:
        request = Request("/v2/user/unknownpath")
        assert runtime.request(request) == {"send": 1}
        assert runtime.request(request) == {"send": 1}  # served for the other key of the same owner
        other = RequestOptions(api_key=Key("owner-b-key-0003", owner=2))
        assert runtime.request(request, options=other) == {"send": 2}
        clock.advance(29)
        assert runtime.request(request) == {"send": 3}
    assert sends == ["0001", "0003", "0002"]


# Retry-After as HTTP-date -------------------------------------------------------------------------


def test_retry_after_http_date_is_honoured() -> None:
    clock = VirtualClock(epoch=1_700_000_000)
    when = format_datetime(datetime.fromtimestamp(1_700_000_003, tz=timezone.utc), usegmt=True)
    sdk, _ = _client(
        [httpx.Response(503, headers={"Retry-After": when}), json_response(TIMESTAMP)], clock=clock,
    )
    with sdk:
        assert sdk.raw_get("/torn/timestamp") == TIMESTAMP
    assert clock.monotonic() >= 3


def test_user_agent_carries_the_sdk_version() -> None:
    from torn_sdk import SDK_VERSION

    sdk, mock = _client([json_response(TIMESTAMP)])
    seen: list[str] = []
    original = mock._respond

    def capture(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return original(request)

    mock.handler = capture
    with sdk:
        sdk.raw_get("/torn/timestamp")
    assert seen == [f"Torn-Python-SDK/{SDK_VERSION}"]


# Open unions --------------------------------------------------------------------------------------


def test_unknown_union_shapes_are_kept_in_tolerant_mode_and_rejected_in_strict_mode() -> None:
    from pydantic import ValidationError as PydanticValidationError

    from torn_sdk import models
    from torn_sdk._model import UnknownVariant, decode_payload

    payload = {"competition": {"name": "Winter Games", "snowballs": 7}}
    decoded = decode_payload(models.UserCompetitionResponse, payload)
    assert isinstance(decoded.competition, UnknownVariant)
    assert not decoded.competition.is_known and decoded.competition.raw == payload["competition"]
    assert decoded.model_dump(mode="json") == payload
    with pytest.raises(PydanticValidationError):
        decode_payload(models.UserCompetitionResponse, payload, strict=True)


# Facade return types ------------------------------------------------------------------------------


def test_facades_have_typed_return_values() -> None:
    from torn_sdk import compatibility
    from torn_sdk._generated_resources import AsyncFaction, AsyncTorn, Company, Faction, Torn

    # V1-only names without a schema have no untyped helper; raw_selection still reaches them.
    for cls, name in ((Faction, "armorynews"), (Torn, "rankedwars"), (AsyncFaction, "currency"), (AsyncTorn, "raids")):
        assert not hasattr(cls, name) and not hasattr(cls, f"{name}_raw"), name
    # Target-dependent selections decode into the merged compatibility model.
    assert Company.profile.__annotations__["return"] in ("compatibility.CompanyProfileBundle",)
    assert callable(Company.detailed) and callable(Torn.stock)
    stock = {"stocks": {"id": 7, "acronym": "TCT", "name": "Torn City Times", "current_price": 1.5}}
    sdk, mock = _client([json_response(stock)])
    with sdk:
        result = sdk.torn().stock(7)
    assert isinstance(result, compatibility.TornStockBundle)
    sent = mock.requests[0]
    assert sent.path.endswith("/torn/7/stocks") or ("id", "7") in sent.query, sent
