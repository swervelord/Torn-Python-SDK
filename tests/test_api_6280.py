"""Torn API 6.28.0: player lists, referrals, blood type, income chart, item bonuses, news cursor, crime payouts."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from torn_sdk import models
from torn_sdk._model import decode_payload
from torn_sdk.access import access_level
from torn_sdk.operations import GetMyPlayerListsParams
from torn_sdk.testing import json_response, mock_sdk

BLOOD: Any = json.loads("""{"bloodtype":{"type":"AB-","bag":{"id":739,"name":"Blood Bag : AB-"},"compatible_bags":[{"id":739,"name":"Blood Bag : AB-"}]}}""")
CHART: Any = json.loads("""{"incomechart":{"chart":[{"timestamp":1765756800,"income":500,"stock":[{"id":1,"income":500,"amount":5}]}],"totals":{"income":500,"amount":5,"stock":[{"id":1,"income":500,"amount":5}]}}}""")
BONUSES: Any = json.loads("""{"itembonuses":[{"id":1,"name":"Achilles","description":"Increased foot damage","type":"Weapon","items":[1,2]}]}""")
REFERRALS: Any = json.loads("""{"referrals":[{"id":1,"name":"A","level":5,"status":{"description":"Okay","details":null,"state":"Okay","color":"green","until":null},"signed_up":1,"last_action":{"status":"Offline","timestamp":1,"relative":"1 hour ago"}}],"_metadata":{"links":{"next":null,"prev":null},"total":1}}""")
NEWS: Any = json.loads("""{"news":[],"_metadata":{"links":{"next":null,"prev":null},"nanostamp":"1765756800000000001"}}""")
PLAYERS: Any = json.loads("""{"playerlists":[{"id":1,"name":"A","level":5,"faction_id":null,"description":null,"status":{"description":"Okay","details":null,"state":"Okay","color":"green","until":null},"last_action":{"status":"Offline","timestamp":1,"relative":"1 hour ago"}}],"_metadata":{"links":{"next":null,"prev":null}}}""")
NEXT = "https://api.torn.com/v2/user/playerlists?cat=targets&limit=1&offset=1"


def step(seen: list[httpx.Request], body: Any) -> Callable[[httpx.Request], httpx.Response]:
    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return json_response(body)

    return respond


def query(request: httpx.Request) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(str(request.url)).query).items()}


def test_new_selections_decode_strictly() -> None:
    blood = decode_payload(models.UserBloodTypeResponse, BLOOD, strict=True).bloodtype
    assert blood is not None and blood.type == models.UserBloodTypeType.AB_MINUS
    assert decode_payload(models.UserBloodTypeResponse, {"bloodtype": None}, strict=True).bloodtype is None
    assert decode_payload(models.CompanyIncomeChartResponse, CHART, strict=True).incomechart.totals.income == 500
    assert decode_payload(models.TornItemBonusesResponse, BONUSES, strict=True).itembonuses[0].items == [1, 2]
    assert decode_payload(models.UserReferralsResponse, REFERRALS, strict=True).referrals[0].signed_up == 1
    assert decode_payload(models.UserPlayerListsResponse, PLAYERS, strict=True).playerlists[0].description is None


@pytest.mark.parametrize(("operation", "level"), [
    ("getMyBloodType", "minimal"), ("getMyReferrals", "minimal"), ("getMyPlayerLists", "limited"),
    ("getMyCompanyIncomeChart", "limited"), ("getTornItemBonuses", "public"),
])
def test_access_levels(operation: str, level: str) -> None:
    assert access_level(operation) == level


def test_player_lists_pager() -> None:
    first = {**PLAYERS, "_metadata": {"links": {"next": NEXT, "prev": None}}}
    seen: list[httpx.Request] = []
    client, _ = mock_sdk([step(seen, first), step(seen, PLAYERS)])
    with client:
        items = list(client.get_my_player_lists_items(GetMyPlayerListsParams(cat="targets")))
    assert [item.name for item in items] == ["A", "A"]
    assert query(seen[0])["cat"] == "targets" and query(seen[1])["offset"] == "1"


def test_item_bonus_ids_and_news_cursor() -> None:
    seen: list[httpx.Request] = []
    client, _ = mock_sdk([step(seen, BONUSES), step(seen, NEWS)])
    with client:
        client.torn().itembonuses(path_args={"ids": "1,2"})
        news = client.faction().news(cat="main", nanostamp="1765756800000000001")
    assert "1,2" in seen[0].url.path + query(seen[0]).get("id", "")
    assert query(seen[1])["nanostamp"] == news.metadata.nanostamp == "1765756800000000001"


def test_crime_payout_amount_and_stored_payloads() -> None:
    stored: dict[str, Any] = {"type": "balance", "percentage": 80, "paid_by": 1, "paid_at": 2}
    model = models.FactionCrimeRewardPayout
    assert decode_payload(model, {**stored, "amount": 5_000_000_000}, strict=True).amount == 5_000_000_000
    assert decode_payload(model, {**stored, "amount": None}, strict=True).amount is None
    assert decode_payload(model, stored).amount is None
    with pytest.raises(Exception, match="amount"):
        decode_payload(model, stored, strict=True)


def test_key_log_parameter_values_are_strings_or_integers() -> None:
    log = json.loads("""{"log":[{"timestamp":1,"type":"user","selections":"log","id":null,"comment":null,"ip":"203.0.113.9","parameters":[{"name":"limit","value":2},{"name":"cat","value":"main"}],"is_cached":false}]}""")
    parameters = decode_payload(models.KeyLogResponse, log, strict=True).log[0].parameters
    assert parameters is not None and [item.value for item in parameters] == [2, "main"]
