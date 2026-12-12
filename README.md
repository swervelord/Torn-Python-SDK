# Torn Python SDK

Typed sync and async Python clients for the official [Torn API](https://www.torn.com/swagger.php), with key rotation, rate limiting, batching and pagination built in.

Supports Torn API v2 **6.24.1**, plus the v1 selections that v2 does not serve yet: **250 exact operations**, **786 component schemas**, **215 selection helpers**, **72 paginated operations** and **3 CSV operations**. Python 3.10 to 3.14. Fully typed (ships `py.typed`; the package itself is checked with `mypy --strict`).

## Install

The package is not on PyPI yet. Install the tagged release from GitHub:

```sh
pip install "torn-python-sdk @ git+https://github.com/swervelord/Torn-Python-SDK@v1.1.0"
```

With uv:

```sh
uv add "torn-python-sdk @ git+https://github.com/swervelord/Torn-Python-SDK@v1.1.0"
```

In a `requirements.txt`, or in the `dependencies` list of a `pyproject.toml`, use the same string: `torn-python-sdk @ git+https://github.com/swervelord/Torn-Python-SDK@v1.1.0`. The distribution is called `torn-python-sdk`; you import `torn_sdk`. Runtime dependencies are `httpx`, `pydantic` 2 and `typing-extensions`.

## Quickstart

Create a key under Settings > API Keys in Torn and put it in the environment, or in a `.env` file in the working directory. Keep keys out of source code and logs.

```sh
export TORN_API_KEY=your-key          # PowerShell: $env:TORN_API_KEY = "your-key"
```

```python
from torn_sdk import TornClient

with TornClient.from_env() as torn:
    me = torn.get_my_basic_information()
    print(f"{me.profile.name} [{me.profile.id}] level {me.profile.level}: {me.profile.status.description}")
```

The same call with asyncio:

```python
import asyncio

from torn_sdk import AsyncTornClient


async def main() -> None:
    async with AsyncTornClient.from_env() as torn:
        me = await torn.get_my_basic_information()
        print(me.profile.name, me.profile.level)


asyncio.run(main())
```

### In a discord.py bot

Create one `AsyncTornClient` for the bot's lifetime so every command shares the connection pool and the per-key rate budget, and close it when the bot shuts down.

```python
import os

import discord
from discord import app_commands

from torn_sdk import AsyncTornClient, TornError


class Bot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.torn = AsyncTornClient.from_env()

    async def setup_hook(self) -> None:
        await self.tree.sync()

    async def close(self) -> None:
        await self.torn.aclose()
        await super().close()


bot = Bot()


@bot.tree.command(description="Show a Torn player's level and status")
async def player(interaction: discord.Interaction, user_id: int) -> None:
    try:
        info = await bot.torn.user(user_id).basic()
    except TornError as error:
        await interaction.response.send_message(f"Torn API error: {error.kind} {error.code}")
        return
    profile = info.profile
    await interaction.response.send_message(
        f"{profile.name} [{profile.id}] level {profile.level}: {profile.status.description}"
    )


bot.run(os.environ["DISCORD_TOKEN"])
```

## Authentication & keys

```python
from torn_sdk import Key, RequestOptions, TornClient

torn = TornClient("your-key")                     # one key
torn = TornClient(keys=["key-one", "key-two"])    # a pool, rotated across healthy keys
torn = TornClient(keys=[Key("key-one", access="limited", owner=1234)])  # known access level and owner
torn = TornClient.from_env()                      # TORN_API_KEYS or TORN_API_KEY

# Web apps: one shared client, and each visitor's own key on their calls. No default key is needed.
site = TornClient()
me = site.get_my_basic_information(options=RequestOptions(api_key="visitor-key"))
```

Keys are sent in the `Authorization: ApiKey ...` header, never in the URL, on both API v1 and v2. They are held as `Key` objects that only ever show `***` plus the last four characters in `repr`, `str`, hook traces and error messages. `key_states()` reports each key's masked hint, state (`healthy`, `rate_limited` or `disabled`), remaining budget, access level and owner.

`from_env()` reads these variables. The process environment wins over `./.env`, and blank values count as unset. Pass `environ=` for an explicit mapping, `dotenv=` to choose or disable the file, and `config=` for a base `RuntimeConfig`.

| Variable (aliases) | Meaning |
| --- | --- |
| `TORN_API_KEYS` / `TORN_API_KEY` | comma-separated pool (takes precedence) / single key |
| `TORN_VALIDATION` | `tolerant` (default) or `strict` decoding |
| `TORN_MAX_ATTEMPTS` (`TORN_ATTEMPTS`) | total sends per request (default 4) |
| `TORN_MAX_IN_FLIGHT` (`TORN_CONCURRENCY`) | concurrent requests (default 8) |
| `TORN_RATE_LIMIT_PER_KEY_PER_MIN`, `TORN_RATE_LIMIT_PER_IP_PER_MIN` | rate budgets (default 100 and 5000) |
| `TORN_HTTP_TIMEOUT_SECS`, `TORN_NETWORK_RETRY_BACKOFF_MS`, `TORN_CACHE_TTL_SECS` | attempt timeout, base backoff, fallback cache TTL |
| `TORN_USER_AGENT` | User-Agent override |
| `TORN_API_BASE_URL_V2` (`TORN_BASE_URL`), `TORN_API_BASE_URL_V1` | API origins |

## Typed calls

There are two ways to call Torn, and both return pydantic models from `torn_sdk.models`:

- **Exact operations**: one method per Torn v2 endpoint, named after its OpenAPI operation ID in snake case (`getFactionMembers` is `get_faction_members`). Parameters are typed objects from `torn_sdk.operations`; leave them out when nothing is required.
- **Resource facades**: `user()`, `faction()`, `market()`, `torn()`, `company()`, `property()`, `racing()`, `forum()` and `key()`, each taking an optional ID, with one method per selection and filters as keyword arguments.

```python
from torn_sdk import TornClient, UnknownVariant
from torn_sdk.operations import GetFactionMembersParams

FACTION_ID = 9533

with TornClient.from_env() as torn:
    # Faction members: who is online, who is in hospital.
    roster = torn.get_faction_members(GetFactionMembersParams(id=FACTION_ID))
    for member in roster.members:
        print(member.name, member.level, member.last_action.status, member.status.description)

    # The same data through the facade; torn.faction().members() is your own faction.
    roster = torn.faction(FACTION_ID).members()

    # Item market listings for Xanax (item 206).
    market = torn.market(206).itemmarket(limit=10)
    print(market.itemmarket.item.name, "average", market.itemmarket.item.average_price)
    for listing in market.itemmarket.listings:
        if not isinstance(listing, UnknownVariant):
            print(listing.price, "x", listing.amount)

    # Price history and another player's public profile.
    history = torn.market(206).itemhistory(limit=25)
    duke = torn.user(4).profile()
    print(duke.profile.name, duke.profile.rank)
```

Selections that Torn adds between spec releases still work: `typed_selection(name, Model)` decodes into a model you choose and `raw_selection(name)` returns JSON. Two selections Torn has renamed also keep their old names as aliases that send the new name: `faction().dirtbombs()` is `faction().dirtybombs()` and `user().itemmod()` is `user().itemmods()`. Wire names that are Python keywords get a trailing underscore (`from_`, `list_`). Models serialize back to Torn's JSON with `model_dump(mode="json", by_alias=True)`.

## Batching

Torn lets you combine several selections of one resource in a single request. That counts as one call against the rate limit instead of several.

```python
from torn_sdk import TornClient, selections

with TornClient.from_env() as torn:
    result = torn.user().batch(selections.user.profile, selections.user.bars, selections.user.money)
    profile = result.get(selections.user.profile).profile
    bars = result.get(selections.user.bars).bars
    money = result.get(selections.user.money).money
    print(profile.name, f"energy {bars.energy.current}/{bars.energy.maximum}", f"wallet ${money.wallet:,}")
    for failure in result.failures:
        print("failed:", failure.selection, failure.kind, failure.error)
```

That sends one request, `GET /v2/user?selections=profile,bars,money`. `result.get(token)` returns the typed value for that selection or raises that selection's own error. Selections Torn cannot combine (CSV exports, v1-only selections, ones that take a different kind of ID) are split into separate requests automatically. If Torn rejects a combined call with code 4 (wrong fields), each selection is retried once on its own, so one bad selection does not fail the rest. `result.field(name)` returns a selection's raw JSON. `torn.user().plan(...)` shows the planned requests without sending anything.

## Pagination

Every operation whose response carries `_metadata.links` has a `*_pages` method that yields whole pages and, for list endpoints, an `*_items` method that yields the entries across pages. `max_pages` and `limit` cap the walk, and `backwards=True` follows `prev` links. Each page is one request against the rate limit.

```python
from torn_sdk import TornClient
from torn_sdk.operations import GetMyAttacksParams, GetMyFactionNewsParams, GetMyLogsParams, SearchForumPostsParams

with TornClient.from_env() as torn:
    # Your last 200 attacks (limited key).
    for attack in torn.get_my_attacks_items(GetMyAttacksParams(limit=100), limit=200):
        attacker = attack.attacker.name if attack.attacker else "Someone"
        print(attack.started, attacker, attack.result, attack.defender.name)

    # Faction armory news, newest first (minimal key with faction API access in game).
    news = GetMyFactionNewsParams(cat="armoryAction", limit=100)
    for entry in torn.get_my_faction_news_items(news, max_pages=3):
        print(entry.timestamp, entry.text)

    # Your activity log (full key).
    for log in torn.get_my_logs_items(GetMyLogsParams(limit=50), max_pages=2):
        print(log.timestamp, log.details.title)

    # Attacks by ID instead of timestamp: with sortby="id", from/to are attack IDs.
    for attack in torn.get_my_attacks_items(GetMyAttacksParams(sortby="id", from_=1_000_000, sort="ASC"), max_pages=2):
        print(attack.id, attack.result)

    # Forum search (public key): 20 posts per page, at most 20 searches per player per minute.
    search = SearchForumPostsParams(name='+xanax -sell "buy now"', filters="titles")
    for post in torn.search_forum_posts_items(search, max_pages=2):
        print(post.thread_title, post.author.username)
```

The async client has the same methods; iterate them with `async for`. `raw_pages(path)` and `raw_items(path)` walk any path as JSON. Page links are only followed on the configured API origin, and the key stays in the header.

## Errors

Every failure is a `TornError`. `error.kind` is one of `api`, `http`, `transport`, `decode`, `validation`, `no_usable_keys`, `timeout` or `cancelled`, and `error.code` is the Torn error code (a `TornErrorCode`) when Torn returned one.

```python
from torn_sdk import NoUsableKeysError, TornClient, TornError, TornErrorCode

with TornClient.from_env() as torn:
    try:
        me = torn.get_my_basic_information()
    except NoUsableKeysError as error:
        # No key in the pool can make this call: code 2 (incorrect key), 13 (owner inactive),
        # 18 (paused), 16 (access level too low) or 14 (daily read limit).
        print("Check your API key:", error.code)
    except TornError as error:
        if error.code == TornErrorCode.TOO_MANY_REQUESTS:
            print("Still rate limited after waiting; try again in a minute")
        else:
            print(f"Torn request failed ({error.kind}): {error}")
```

Torn currently answers errors with HTTP 200. `RuntimeConfig(http_status_codes=True)` (or `TORN_HTTP_STATUS_CODES=true`) sends `X-Http-Status-Codes: true` on v2 requests so errors carry their real status; Torn plans this as the v2 default on June 1, 2027. Either way the JSON error body becomes an `ApiError` with `code` and the HTTP `status`; a non-JSON error response is an `HttpError`.

The codes you will meet most often, and what the SDK does with each:

| Code | Meaning | SDK behaviour |
| --- | --- | --- |
| 2 | Incorrect key | Key disabled for the client's lifetime and the next key tried; `NoUsableKeysError` when none is left. |
| 5 | Too many requests | Waits for the key's rate window, then retries. |
| 8 | IP blocked | Fails at once; never retried. |
| 9 | API disabled | Fails at once. |
| 13 | Key disabled because the owner is inactive | Key disabled for the client's lifetime; next key tried. |
| 14 | Daily read limit reached | Key skipped until UTC midnight; next key tried. |
| 16 | Access level too low | Another key tried for this request only. |
| 17, 24 | Backend error, closed temporarily | Retried with exponential backoff. |
| 18 | Key paused by its owner | Key disabled for the client's lifetime; next key tried. |
| 22, 23 | Selection only available in API v1 / v2 | Re-sent once on the other API version. |

`TornErrorCode` covers every documented code (0 to 33) and keeps unknown numbers. `is_key_error()`, `is_rate_limit()`, `is_access_error()`, `is_retryable()` and `is_transient()` classify any exception. A `DecodeError` names the operation, the JSON path and the expected shape, with a redacted excerpt of the body.

## Rate limits & retries

Torn allows **100 requests per user per rolling 60 seconds**, shared by all keys of that player, and **5,000 per IP per rolling 60 seconds**. Each request ages out on its own; there is no fixed-minute reset. The SDK keeps a rolling 60-second budget per key. When the budget is spent it **waits** for the window to free up instead of sending a request Torn would reject, and with several keys it uses whichever one has budget left. Keys of the same player share one budget when you declare `Key(key, owner=player_id)` or pass `detect_key_owners=True` (one `key/info` call per key). All keys also share a rolling per-IP budget of 5000 requests. These budgets are local to the process: other processes or services using the same player's keys or the same IP are invisible to it, and a key whose owner is unknown is budgeted on its own. Torn logs requests it answers from its own cache (`is_cached` in `key/log`), but those do not use key quota; responses from the SDK's optional cache make no request at all.

To stop a Discord command or a web request from waiting too long, give the call a deadline:

```python
import time

from torn_sdk import RequestOptions, TornClient

with TornClient.from_env() as torn:
    me = torn.get_my_basic_information(options=RequestOptions(deadline=time.monotonic() + 5))
```

If the deadline passes while waiting or retrying, the call raises a `TornError` with `kind == "timeout"`. Retries use capped exponential backoff with full jitter and honour `Retry-After`. Tune the defaults with `RuntimeConfig` (`max_attempts`, `key_per_minute`, `max_concurrency`, `timeout` and more) and single calls with `RequestOptions`. Torn does not allow API traffic through proxies, so the SDK has no proxy settings and ignores proxy environment variables.

## Access levels

Each Torn endpoint needs a minimum key access level: `public`, `minimal`, `limited` or `full`. Custom keys grant individual selections, and Torn checks those itself. For example, profiles, faction members and market data are public; bars and faction news need minimal; attacks, events and money need limited; logs need full.

```python
from torn_sdk import TornClient, access_level, required_access

print(access_level("getMyAttacks"))                           # limited
print(required_access("user", ["profile", "bars", "money"]))  # limited

with TornClient.from_env() as torn:
    info = torn.get_key_info()
    print(info.info.access.type)                              # for example "Limited Access"
```

`operation_for_path("/v2/user/bazaar")` finds the operation behind a path. With `check_access=True` the client refuses, before sending, any call its keys' known access level cannot make, and raises `AccessError`. Declare levels with `Key(..., access="limited")` or discover them with `detect_key_access()`.

## Forward compatibility

Torn adds fields and enum values between spec releases. Decoding is tolerant by default: unknown fields are kept on the model, unknown enum values decode with `is_known == False` and keep their raw value, and a union value that matches no known shape becomes an `UnknownVariant` holding the raw JSON. Strict decoding turns all of those into a `DecodeError`. Enable it per call with `strict=True`, or client-wide with `RuntimeConfig(validation="strict")` or `TORN_VALIDATION=strict`. Strict mode suits tests; tolerant mode suits production.

The SDK also corrects a few places where Torn's live responses differ from the published spec (for example, `/torn/{ids}/itemstats` returns `itemstats`, not `itemdetails`). The corrections are listed in `spec/shared/spec-overrides.json`. Exact calls and facades accept extra query parameters through `query=`.

## Caching

Caching is off by default. Pass `cache=MemoryCache(max_entries=500)` to either client, or your own implementation of the `Cache` protocol (backed by Redis, say). Successful responses are cached for the endpoint's documented cache time, or 29 seconds when Torn documents none. Errors are never cached. Entries are scoped to the key's owner when known and to a key fingerprint otherwise, so one player's data is never served to another player's key. Skip the cache for one call with `RequestOptions(no_cache=True)`.

## Hooks

Pass `hooks=Hooks(on_request=..., on_response=..., on_retry=..., on_error=...)` for logging or metrics. Callbacks receive a `RequestTrace` with the operation, the URL (credentials removed), the attempt number, status, duration, masked key hint, whether it was a cache hit, and the Torn `error_code`. A hook that raises does not break the request.

```python
import logging

from torn_sdk import Hooks, RequestTrace, TornClient, TornError

log = logging.getLogger("torn")


def on_retry(trace: RequestTrace, error: TornError, delay: float) -> None:
    log.warning("retrying %s in %.1fs (attempt %d): %s", trace.operation, delay, trace.attempt, error)


torn = TornClient.from_env(hooks=Hooks(on_retry=on_retry))
```

## Testing

`torn_sdk.testing` gives you a client backed by a scripted mock transport, so your tests never touch the network.

```python
from torn_sdk.testing import json_response, mock_sdk, torn_error


def test_retries_after_rate_limit() -> None:
    sdk, mock = mock_sdk([torn_error(5, headers={"Retry-After": "1"}), json_response({"timestamp": 42})])
    with sdk:
        assert sdk.get_torn_timestamp().timestamp == 42
    mock.assert_request(1, "/v2/torn/timestamp")
    assert mock.remaining() == 0
```

Scripts can return JSON (`json_response`), Torn errors (`torn_error`), network errors (`network_error`), text (`text_response`) or fixture files (`respond_fixture`). `mock_async_sdk` is the async version. The mock clients run on a `VirtualClock`, so rate-limit and backoff waits are instant. Recorded requests keep only a key hint.

## Raw access

```python
from torn_sdk import TornClient

with TornClient.from_env() as torn:
    data = torn.raw_get("/user", {"selections": "profile,bars"})                # API v2, JSON
    legacy = torn.raw_get("/user/", {"selections": "networth"}, version="v1")   # API v1
    csv_text = torn.get_factions_snapshot()                                     # CSV endpoints return str
```

`raw_typed(path, Model, query)` decodes into a generated model or your own. Raw calls go through the same keys, rate limits, retries and cache as typed calls. Both clients accept an HTTPX transport (`transport=`) for custom networking.

## Helpers

`torn_sdk.helpers` builds Torn links (`profile_url`, `attack_url`, `faction_url`, `company_url`, `bazaar_url`, `item_market_url`, `trade_url`, `forum_thread_url`, `property_url`, `send_message_url`, `search_url`) and works with Torn City Time, which is UTC (`tct_now`, `tct_timestamp`, `from_torn_timestamp`, `to_torn_timestamp`, `format_tct`, `format_tct_datetime`, `tct_start_of_day`, `next_tct_midnight`, `ms_until_tct_midnight`).

```python
from torn_sdk.helpers import attack_url, format_tct_datetime, ms_until_tct_midnight, profile_url

print(profile_url(4), attack_url(4))
print(format_tct_datetime(1733400000))
print(f"Daily reset in {ms_until_tct_midnight() // 60000} minutes")
```

## Versioning

The SDK follows semantic versioning. `torn_sdk.__version__` (also exported as `SDK_VERSION`) is sent in the default `User-Agent: Torn-Python-SDK/1.1.0`. `SPEC_VERSION` and `SPEC_SHA256` identify the Torn OpenAPI document the SDK was generated from. Everything is generated ahead of time and shipped in the package; nothing is read or downloaded at runtime. When Torn publishes a new API version, a new SDK release regenerates the models. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Regenerating from a new Torn API spec

For maintainers. Set up a development environment with `python -m pip install -e ".[dev]"`, then:

1. Pin the new document with `python scripts/refresh_spec.py`. It downloads `https://www.torn.com/swagger/openapi.json` (or takes a file path or URL), writes `spec/openapi-<version>.json`, removes the previous document and records the sha256 in `spec/provenance.json`.
2. Run `python scripts/generate.py`. It rebuilds the models, operations, selections and routing tables in `src/torn_sdk`, plus `spec/routing-manifest.json` and `spec/typing-report.json`. `python scripts/generate_error_codes.py` rebuilds the error catalog from `spec/shared/error-codes.json`.
3. Review the diff. Update `spec/shared/access-levels.json` if Torn changed access levels, and `spec/shared/spec-overrides.json` if Torn fixed or introduced a spec defect (the generator fails on overrides that no longer match). Then run the checks CI runs:

```sh
python scripts/generate.py --check
python scripts/generate_error_codes.py --check
python -m pytest -m "not live"
python -m ruff check .
python -m mypy src/torn_sdk examples/typed_consumer.py
```

To test against the real API, set `TORN_API_KEY` and run `python -m pytest -m live -s`. The sweep paces itself under the rate limit and reports access errors separately from decoding failures.
