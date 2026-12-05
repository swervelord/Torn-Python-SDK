"""Recorded Torn API responses decode into the current models and serialize back unchanged."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from torn_sdk import ValidationError, models, operations
from torn_sdk._model import decode_payload
from torn_sdk.testing import json_response, mock_sdk

FIXTURES = Path(__file__).parent / "fixtures" / "recorded"

RESPONSES = {
    "faction_headlines": operations.get_my_faction_headlines.response,
    "faction_ochistory": operations.get_my_faction_organized_crime_history.response,
    "faction_rankedwars": operations.get_my_faction_ranked_wars_history.response,
    "faction_reports_stockanalysis": models.ReportsResponse,
    "key_info": operations.get_key_info.response,
    "market_auctionhouse_ongoing": operations.get_market_auction_house.response,
    "market_itemhistory": operations.get_market_item_history.response,
    "market_pointshistory": operations.get_market_points_history.response,
    "racing_races_available": models.RacingRacesResponse,
    "torn_attacklog": models.AttackLogResponse,
    "torn_calendar": models.TornCalendarResponse,
    "torn_headlines": operations.get_torn_headlines.response,
    "user_auctionhouse": operations.get_my_auction_house_listings.response,
    "user_bazaar": operations.get_my_bazaar.response,
    "user_bazaar_empty": operations.get_my_bazaar.response,
    "user_criminalrecord_v1": operations.get_my_criminal_record.response,
    "user_criminalrecord_v2": operations.get_my_criminal_record.response,
    "user_display": operations.get_my_display_case.response,
    "user_gym": models.UserGymResponse,
    "user_honors_basic": operations.get_my_honors.response,
    "user_honors_detailed": operations.get_my_honors.response,
    "user_log": models.UserLogsResponse,
    "user_medals_detailed": operations.get_my_medals.response,
}


def fixture(name: str) -> object:
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def test_every_recorded_fixture_is_covered() -> None:
    names = {path.stem for path in FIXTURES.glob("*.json")} - {"torn_rankedwartemplates"}
    assert names == set(RESPONSES)


@pytest.mark.parametrize("name", RESPONSES)
def test_recorded_responses_round_trip(name: str) -> None:
    payload = fixture(name)
    model = decode_payload(RESPONSES[name], payload)
    assert model.model_dump(mode="json", by_alias=True, exclude_unset=True) == payload


def test_award_helpers_select_the_requested_contract_for_empty_and_nonempty_payloads() -> None:
    basic = fixture("user_honors_basic")
    detailed = fixture("user_honors_detailed")
    client, transport = mock_sdk([
        json_response(basic),
        json_response(detailed),
        json_response({"medals": []}),
    ])
    with client:
        assert isinstance(client.user().honors_basic(), models.UserHonorsResponse)
        assert isinstance(client.user().honors_detailed("crimes"), models.UserHonorsDetailedResponse)
        assert client.user().medals_detailed("latest").medals == []
        with pytest.raises(ValidationError):
            client.user().honors_detailed(models.UserHonorsCategory.ALL)
    transport.expect_request(0, "/v2/user/honors", query={"cat": "all"})
    transport.expect_request(1, "/v2/user/honors", query={"cat": "crimes"})
    transport.expect_request(2, "/v2/user/medals", query={"cat": "latest"})
    transport.assert_done()


def test_named_raw_wrappers_return_json_and_csv_without_decoding_models() -> None:
    client, transport = mock_sdk([
        json_response({"name": "raw-only"}),
        httpx.Response(200, text="id,name\n1,Torn\n", headers={"Content-Type": "text/csv"}),
    ])
    with client:
        assert client.user().profile_raw() == {"name": "raw-only"}
        assert client.user().snapshot_raw() == "id,name\n1,Torn\n"
    transport.expect_request(1, "/v2/user/snapshot")
    transport.assert_done()
