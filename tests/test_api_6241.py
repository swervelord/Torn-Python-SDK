"""Torn API 6.24.1: forum search, sortby, opt-in HTTP status codes, key-log fields, reward uids, January 2027 shapes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from torn_sdk import models
from torn_sdk._model import decode_payload
from torn_sdk.access import access_level
from torn_sdk.errors import ApiError, HttpError, NoUsableKeysError, TornError, is_key_error, is_rate_limit, is_retryable
from torn_sdk.operations import (
    GetMyAttacksParams,
    GetMyFactionOrganizedCrimesParams,
    OPERATIONS,
    SearchForumPostsParams,
)
from torn_sdk.planner import plan_selections
from torn_sdk.runtime import RuntimeConfig
from torn_sdk.testing import json_response, mock_async_sdk, mock_sdk

NEXT = (
    "https://api.torn.com/v2/forum/search?name=%2Bxanax%20-sell%20%22buy%20now%22"
    "&filters=titles&stripTags=false&cursor=abc%3D%3D&limit=20"
)


def post(id_: int) -> dict[str, object]:
    return {
        "id": id_, "thread_id": 7, "author": {"id": 1, "username": "Tester", "karma": 3}, "is_legacy": False,
        "is_topic": False, "is_edited": False, "is_pinned": False, "created_time": 1765000000, "edited_by": None,
        "has_quote": False, "quoted_post_id": None, "content": "hi", "likes": 0, "dislikes": 0,
        "thread_title": "Thread", "forum_id": 2,
    }


def page(ids: list[int], next_: str | None) -> dict[str, object]:
    return {"search": [post(i) for i in ids], "_metadata": {"links": {"next": next_, "prev": None}, "total": 23}}


Captured = list[httpx.Request]


def capture(seen: Captured, response: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    def step(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return response

    return step


def query(request: httpx.Request) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(str(request.url)).query).items()}


# Forum search


def test_forum_search_operation_access_and_standalone_plan() -> None:
    assert OPERATIONS["searchForumPosts"].path == "/forum/search"
    assert access_level("searchForumPosts") == "public"
    plan = plan_selections("forum", ["categories", "search", "lookup"], query={"name": "+a"})
    search = [call for call in plan.calls if "search" in call.selections]
    assert len(search) == 1 and search[0].path == "/forum/search" and search[0].selections == ("search",)


def test_forum_search_encodes_operators_and_decodes_composed_post() -> None:
    seen: Captured = []
    client, _ = mock_sdk([capture(seen, json_response(page([1, 2], None)))], config=RuntimeConfig(jitter=False, validation="strict"))
    with client:
        result = client.forum().search(name='+xanax -sell "buy now"', target=4, cat=2, filters="titles", striptags="false")
    url = str(seen[0].url)
    assert seen[0].url.path == "/v2/forum/search"
    assert "%2Bxanax" in url and "key=" not in url
    assert query(seen[0]) == {"name": '+xanax -sell "buy now"', "target": "4", "cat": "2", "filters": "titles", "striptags": "false"}
    assert result.search[0].thread_title == "Thread" and result.search[0].forum_id == 2
    assert result.search[0].author.username == "Tester"


def test_forum_search_pager_follows_cursor_link_sync_and_async() -> None:
    seen: Captured = []
    client, _ = mock_sdk([capture(seen, json_response(page([1, 2], NEXT))), capture(seen, json_response(page([3], None)))])
    with client:
        items = list(client.search_forum_posts_items(SearchForumPostsParams(name='+xanax -sell "buy now"', filters="titles")))
    assert [item.id for item in items] == [1, 2, 3]
    assert query(seen[1]) == {"name": '+xanax -sell "buy now"', "filters": "titles", "stripTags": "false", "cursor": "abc==", "limit": "20"}

    async def run() -> list[int]:
        aclient, _ = mock_async_sdk([json_response(page([1], NEXT)), json_response(page([2], None))])
        async with aclient:
            return [item.id async for item in aclient.search_forum_posts_items(SearchForumPostsParams(name="x"))]

    assert asyncio.run(run()) == [1, 2]


def test_forum_search_link_to_another_origin_is_refused() -> None:
    client, _ = mock_sdk([json_response(page([1], "https://evil.example/v2/forum/search?cursor=x"))])
    with client, pytest.raises(TornError):
        list(client.search_forum_posts_pages(SearchForumPostsParams()))


@pytest.mark.parametrize("status", [200, 429])
def test_forum_search_limit_is_a_rate_limit(status: int) -> None:
    body = {"error": {"code": 5, "error": "Too many requests"}}
    client, _ = mock_sdk([json_response(body, status=status)] * 8, config=RuntimeConfig(jitter=False, max_attempts=1))
    with client, pytest.raises(TornError) as caught:
        client.forum().search(name="x")
    assert is_rate_limit(caught.value)


# sortby

SORTBY = ["getMyAttacks", "getMyAttacksSimplified", "getMyRevives", "getMyRevivesSimplified", "getMyFactionAttacks",
          "getMyFactionAttacksSimplified", "getMyFactionRevives", "getMyFactionRevivesSimplified"]


def test_sortby_on_all_nine_paths_and_generic_faction() -> None:
    for operation in [*SORTBY, "getMyFactionOrganizedCrimes", "getFactionGeneric"]:
        assert "sortby" in {parameter.name for parameter in OPERATIONS[operation].parameters}, operation
    assert OPERATIONS["getMyRevivesSimplified"].path == "/user/revivesFull"


def test_sortby_id_bounds_default_and_deprecated_filters() -> None:
    empty = {"attacks": [], "_metadata": {"links": {"next": None, "prev": None}}}
    seen: Captured = []
    client, _ = mock_sdk([capture(seen, json_response(empty)) for _ in range(3)])
    with client:
        client.get_my_attacks(GetMyAttacksParams(sortby="id", from_=1000, to=2000, sort="ASC"))
        client.get_my_attacks(GetMyAttacksParams())
        client.get_my_attacks(GetMyAttacksParams(filters=["incoming", "idFilter"]))
    assert query(seen[0]) == {"sortby": "id", "from": "1000", "to": "2000", "sort": "ASC"}
    assert "sortby" not in query(seen[1])
    assert query(seen[2]) == {"filters": "incoming,idFilter"}


def test_crime_sortby_and_deprecated_filters() -> None:
    empty = {"crimes": [], "_metadata": {"links": {"next": None, "prev": None}}}
    seen: Captured = []
    client, _ = mock_sdk([capture(seen, json_response(empty)) for _ in range(2)])
    with client:
        client.get_my_faction_organized_crimes(GetMyFactionOrganizedCrimesParams(sortby="executed_at", cat="completed"))
        client.get_my_faction_organized_crimes(GetMyFactionOrganizedCrimesParams(filters="ready_at"))
    assert query(seen[0])["sortby"] == "executed_at" and query(seen[1]) == {"filters": "ready_at"}


def test_pager_keeps_server_id_bounds() -> None:
    link = "https://api.torn.com/v2/user/attacks?limit=2&sortby=id&to=123455&filters=outgoing"
    seen: Captured = []
    client, _ = mock_sdk([
        capture(seen, json_response({"attacks": [], "_metadata": {"links": {"next": link, "prev": None}}})),
        capture(seen, json_response({"attacks": [], "_metadata": {"links": {"next": None, "prev": None}}})),
    ])
    with client:
        list(client.get_my_attacks_pages(GetMyAttacksParams(sortby="id", limit=2)))
    assert query(seen[1]) == {"limit": "2", "sortby": "id", "to": "123455", "filters": "outgoing"}


# HTTP status codes


def headers_for(config: RuntimeConfig, *steps: httpx.Response, version: str = "v2", path: str = "/user/basic") -> list[httpx.Request]:
    seen: Captured = []
    client, _ = mock_sdk([capture(seen, step) for step in steps], config=config)
    with client:
        client.raw_get(path, version=version)  # type: ignore[arg-type]
    return seen


def test_http_status_header_is_opt_in_and_v2_only() -> None:
    off = headers_for(RuntimeConfig(jitter=False), json_response({"ok": 1}))
    assert "X-Http-Status-Codes" not in off[0].headers
    on = RuntimeConfig(jitter=False, http_status_codes=True)
    assert headers_for(on, json_response({"ok": 1}))[0].headers["X-Http-Status-Codes"] == "true"
    assert "X-Http-Status-Codes" not in headers_for(on, json_response({"ok": 1}), version="v1", path="/user/")[0].headers


def test_http_status_header_on_retries_and_async() -> None:
    on = RuntimeConfig(jitter=False, http_status_codes=True)
    seen = headers_for(on, json_response({"error": {"code": 17, "error": "backend"}}, status=500), json_response({"ok": 1}))
    assert [request.headers["X-Http-Status-Codes"] for request in seen] == ["true", "true"]
    captured: Captured = []

    async def run() -> None:
        aclient, _ = mock_async_sdk([capture(captured, json_response(page([1], None)))], config=on)
        async with aclient:
            [item async for item in aclient.search_forum_posts_items(SearchForumPostsParams())]

    asyncio.run(run())
    assert captured[0].headers["X-Http-Status-Codes"] == "true"


def failure(response: httpx.Response, attempts: int = 1) -> BaseException:
    client, _ = mock_sdk([response] * 8, config=RuntimeConfig(jitter=False, max_attempts=attempts, http_status_codes=True))
    with client, pytest.raises(TornError) as caught:
        client.raw_get("/faction/crimes")
    error = caught.value
    return error.last if isinstance(error, NoUsableKeysError) and error.last is not None else error


@pytest.mark.parametrize("status", [200, 403])
def test_code_7_on_200_and_403(status: int) -> None:
    error = failure(json_response({"error": {"code": 7, "error": "Incorrect ID-entity relation"}}, status=status))
    assert isinstance(error, ApiError) and int(error.code) == 7 and error.status == status


def test_auth_error_vs_wrong_selection() -> None:
    assert is_key_error(failure(json_response({"error": {"code": 2, "error": "Incorrect Key"}}, status=403)))
    wrong = failure(json_response({"error": {"code": 4, "error": "Wrong fields"}}, status=400))
    assert not is_key_error(wrong) and int(wrong.code) == 4  # type: ignore[attr-defined]


def test_429_variants_and_code_8() -> None:
    body = {"error": {"code": 5, "error": "Too many requests"}}
    for response in (json_response(body, status=429, headers={"Retry-After": "3"}), json_response(body, status=429)):
        error = failure(response)
        assert is_rate_limit(error) and int(error.code) == 5  # type: ignore[attr-defined]
    bare = failure(httpx.Response(429, text=""))
    assert isinstance(bare, HttpError) and is_rate_limit(bare)
    blocked = failure(json_response({"error": {"code": 8, "error": "IP block"}}, status=403))
    assert int(blocked.code) == 8 and not is_retryable(blocked)  # type: ignore[attr-defined]
    generic = failure(httpx.Response(403, text="<html>Forbidden</html>"))
    assert isinstance(generic, HttpError) and generic.status == 403


def test_5xx_json_and_gateway_then_success() -> None:
    json_error = failure(json_response({"error": {"code": 17, "error": "backend"}}, status=503))
    assert isinstance(json_error, ApiError) and json_error.status == 503 and is_retryable(json_error)
    gateway = failure(httpx.Response(502, text="Bad gateway"))
    assert isinstance(gateway, HttpError) and is_retryable(gateway)
    seen = headers_for(RuntimeConfig(jitter=False, http_status_codes=True), json_response({"error": {"code": 17, "error": "x"}}, status=503), json_response({"profile": {"id": 1}}))
    assert len(seen) == 2


# Key log, reward uids, January 2027 shapes

MODERN = {"log": [{"timestamp": 1765400000, "type": "user", "selections": "basic", "id": None, "comment": None, "ip": "203.0.113.9",
                   "parameters": [{"name": "stripTags", "value": "false"}, {"name": "sortby", "value": "id"}], "is_cached": True}]}
OLD = {"log": [{"timestamp": 1700000000, "type": "user", "selections": "basic", "id": 3, "ip": "203.0.113.9"}]}


def test_key_log_modern_and_stored_rows() -> None:
    row = decode_payload(models.KeyLogResponse, MODERN, strict=True).log[0]
    assert row.is_cached is True and row.parameters is not None and row.parameters[0].value == "false"
    assert decode_payload(models.KeyLogResponse, OLD).log[0].is_cached is None
    with pytest.raises(Exception, match="is_cached"):
        decode_payload(models.KeyLogResponse, OLD, strict=True)


def test_reward_item_uids() -> None:
    assert decode_payload(models.FactionCrimeRewardItem, {"id": 206, "quantity": 2, "uids": [1, 2]}, strict=True).uids == [1, 2]
    assert decode_payload(models.FactionCrimeRewardItem, {"id": 206, "quantity": 0, "uids": []}, strict=True).uids == []
    assert decode_payload(models.FactionCrimeRewardItem, {"id": 206, "quantity": 1}).uids is None


def test_city_stats_communication_before_and_after_january_2027() -> None:
    fields = ["messages", "mails_friends", "mails_coworkers", "mails_spouses", "mails_faction", "mails_total", "chats", "articles",
              "article_views", "article_reads", "events", "total_events", "forum_posts", "forum_threads", "forum_likes",
              "forum_dislikes", "total_messages", "classified_ads_placed", "personals_placed"]
    current = dict.fromkeys(fields, 1)
    scheduled = {k: v for k, v in current.items() if k not in ("mails_friends", "mails_coworkers", "mails_spouses")}
    for shape in (current, scheduled):
        model = models.TornCityStatsResponse
        try:
            decode_payload(model, {"stats": {"communication": shape}})
        except Exception as error:  # other stats sections are required; only communication matters here
            assert "communication." not in str(error), error
