# Changelog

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
