# Changelog

## 1.2.0 — 2026-12-15

- Supports Torn API v2 6.28.0 (256 operations, 806 schemas).
- New selections, with sync and async helpers (and pagers for the paged ones): `user/playerlists`, `user/referrals`, `user/bloodtype`, `company/incomechart` (director only) and `torn/itembonuses` (all bonuses, or by ID).
- `torn/{stockId}/stocks` takes `cat` (`hour`, `day`, `week`, `month`, `year`, `full`) for the chart period.
- `faction/news` takes the `nanostamp` cursor and returns it in `_metadata`. Send it without `to` to page past 100 entries in one second.
- Organized crimes: slot users gain `name` and payouts gain `amount` (null when the rewards included items). Both are optional in tolerant decoding so payloads stored earlier still decode; strict mode reports them as missing.
- Fixed: `key/log` failed to decode when Torn sent a numeric parameter value (`limit`, `from`, `id`, `log`), because the spec documents only strings. The value is now a string or an integer, so typed code that reads it must handle both.
- `user/search` accepts the `isOkay` and `notIsOkay` filters.
- Deprecated by Torn: `user/list`, replaced by `user/playerlists` and removed on June 1, 2027. The same date now applies to crime `filters=<field>` and attack/revive `filters=idFilter`.
- Compatibility note: faction news now has its own response type, `FactionNewsResponse` (previously `NewsResponse`). Company news is unchanged.

## 1.1.0 — 2026-12-12

- Supports Torn API v2 6.24.1 (250 operations, 786 schemas).
- `forum().search()` / `search_raw()`, `search_forum_posts()` and its pagers for `GET /v2/forum/search` (public key). The selection is standalone, so batches send it as its own request. Up to 20 posts per page; Torn allows 20 searches per player per minute (code 5). Pagers follow Torn's links, including `cursor`, `filters` and `stripTags`.
- `sortby` on faction crimes (`created_at`, `executed_at`, `ready_at`, `expired_at`) and on user and faction `attacks`, `attacksfull`, `revives` and `revivesFull` (`timestamp` or `id`; with `id`, `from`/`to` are IDs). Crime `filters=<field>` and attack/revive `filters=idFilter` still work but are deprecated; the current spec removes them on July 1, 2027 (Torn's December 8 post said June 1).
- `RuntimeConfig(http_status_codes=True)` and `TORN_HTTP_STATUS_CODES` opt in to `X-Http-Status-Codes: true` on v2 (off by default). `ApiError.status` now carries the HTTP status the error envelope arrived with.
- Key-log rows gain `is_cached` and `parameters`; organized-crime reward items gain `uids`. They are optional in tolerant decoding so payloads stored earlier still decode; strict mode reports them as missing.
- `torn/stats` communication accepts the January 1, 2027 shape without `mails_friends`, `mails_coworkers` and `mails_spouses` in tolerant mode.
- Compatibility note: those three `torn/stats` fields are now typed `int | None`, so type-checked code that reads them must handle `None`. Torn removes them on January 1, 2027.

## 1.0.0 — 2026-12-05

First stable release of the Python SDK for the official Torn API.

- Supports Torn API v2 6.22.0 (249 operations, 775 schemas), plus the v1 selections that v2 does not serve yet.
- Synchronous `TornClient` and asynchronous `AsyncTornClient` with the same methods, built on HTTPX.
- Typed pydantic models for every response and typed parameter objects for every operation, generated from the official OpenAPI document. Ships `py.typed`.
- Exact methods for every endpoint and resource facades (`user()`, `faction()`, `market()`, `torn()` and more) with one helper per selection.
- Selection batching: compatible selections share one request; the rest are split automatically, with per-selection results and errors.
- Typed pagination (`*_pages` and `*_items`, sync and async) for all 71 paginated operations.
- Key pools with rotation, masked keys, per-call keys for multi-user apps, and `.env` / environment configuration.
- Built-in rate limiting at 100 requests per minute per key (shared by keys of one player) and a per-IP budget; requests wait for budget instead of failing.
- Retries with exponential backoff and `Retry-After`, a policy for every documented Torn error code, deadlines and cancellation.
- Typed errors (`TornError` and subclasses, `TornErrorCode`) with helpers to classify key, rate-limit and access errors.
- Key access-level lookup per operation and selection, with optional checks before sending.
- Tolerant decoding by default (unknown fields, enum values and union shapes are preserved) and an opt-in strict mode.
- Optional response cache scoped per key owner, request hooks, raw JSON access, Torn link and Torn City Time helpers.
- `torn_sdk.testing`: mock clients, a scripted transport and virtual clocks for testing code that uses the SDK.
- Python 3.10, 3.11, 3.12, 3.13 and 3.14.
