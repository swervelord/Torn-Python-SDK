"""Build and decode requests shared by the synchronous and asynchronous clients."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Literal, TypeVar, cast
from urllib.parse import parse_qsl, quote

from pydantic import BaseModel, RootModel
from pydantic import ValidationError as ModelValidationError

from ._contracts import Operation, P, R
from ._decode import decode_response
from .access import operation_for_path, required_access
from .errors import ValidationError
from .runtime import AsyncRuntime, Query, QueryValue, Request, RequestOptions, Runtime

T = TypeVar("T")
RawVersion = Literal["v1", "v2"]


def _query_items(query: Query | None) -> Sequence[tuple[str, QueryValue]]:
    if query is None:
        return ()
    return tuple(query.items()) if isinstance(query, Mapping) else query


def _wire_text(value: object) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _array(value: object) -> bool:
    return isinstance(value, (list, tuple))


def operation_request(operation: Operation[P, R], params: P | None, query: Query | None) -> Request:
    try:
        validated = operation.params.model_validate({}) if params is None else params
    except ModelValidationError:
        raise ValidationError(f"Missing required parameters for {operation.id}") from None
    if not isinstance(validated, operation.params):
        raise ValidationError(f"Expected {operation.params.__name__} for {operation.id}")
    values = cast(
        "Mapping[str, object]",
        validated.model_dump(mode="json", by_alias=True, exclude_unset=True, exclude_none=True),
    )
    path = operation.path
    encoded: list[tuple[str, QueryValue]] = []
    extras = _query_items(query)
    for parameter in operation.parameters:
        value = values.get(parameter.name)
        if value is None:
            continue
        if parameter.location == "path":
            if _array(value):
                text = ",".join(
                    quote(_wire_text(part), safe="") for part in cast(Sequence[object], value)
                )
            else:
                text = quote(_wire_text(value), safe="")
            path = path.replace("{" + parameter.name + "}", text)
        if parameter.location == "query" and not any(name == parameter.name for name, _ in extras):
            if _array(value):
                parts = [_wire_text(part) for part in cast(Sequence[object], value)]
                if parameter.explode:
                    encoded.extend((parameter.name, part) for part in parts)
                else:
                    encoded.append((parameter.name, ",".join(parts)))
            else:
                encoded.append((parameter.name, _wire_text(value)))
    if "{" in path or "}" in path:
        raise ValidationError(f"Missing required path parameters for {operation.id}")
    encoded.extend(extras)
    if not path.startswith("/v2/"):
        path = f"/v2{path}"
    access = operation.access
    if operation.generic:
        names = _selection_names(encoded)
        access = required_access(operation.resource, names) or access
    request = Request(
        path,
        encoded,
        operation.id,
        access,
        operation.cache_ttl,
        expect_json=operation.media_type == "application/json",
    )
    return with_fallback(request)


def raw_request(path: str, query: Query | None, version: RawVersion) -> Request:
    if not path.startswith("/") or path.startswith("//"):
        raise ValidationError("API paths must start with a single slash")
    if version == "v2" and path != "/v2" and not path.startswith("/v2/"):
        path = f"/v2{path}"
    request = Request(path, query)
    if request.path.startswith("/v2/"):
        # A raw call to a known path uses that operation's cache TTL and access level.
        known = operation_for_path(request.path)
        if known is not None and known.media_type == "application/json":
            access = known.access
            if known.generic:
                access = required_access(known.resource, _selection_names(request.query)) or access
            request = replace(request, operation=known.id, access=access, cache_ttl=known.cache_ttl)
    return with_fallback(request)


_RESOURCES = frozenset(("company", "faction", "forum", "key", "market", "property", "racing", "torn", "user"))


def _selection_names(query: Query | None) -> tuple[str, ...]:
    names: list[str] = []
    for name, value in _query_items(query):
        if name == "selections" and value is not None:
            parts = value if isinstance(value, (list, tuple)) else str(value).split(",")
            names.extend(str(part).strip() for part in parts if str(part).strip())
    return tuple(names)


def alternate_request(request: Request) -> Request | None:
    """The same selections and target on the other API version, or ``None`` if not derivable."""
    raw_path, _, inline = request.path.partition("?")
    query = [*parse_qsl(inline, keep_blank_values=True), *_query_items(request.query)]
    if raw_path.startswith("/v2/"):
        segments = raw_path[4:].strip("/").split("/")
        resource, rest = segments[0], segments[1:]
        if resource not in _RESOURCES or len(rest) > 2 or any("{" in part for part in rest):
            return None
        target: str | None = None
        names: tuple[str, ...]
        if not rest:
            ids = [str(value) for name, value in query if name == "id" and value is not None]
            target = ids[0] if ids else None
            names = _selection_names(query)
            kept = [(name, value) for name, value in query if name not in ("id", "selections")]
        else:
            if len(rest) == 2:
                target, name = rest
            elif rest[0].isdigit():
                target, name = rest[0], ""
            else:
                name = rest[0]
            names = (name,) if name else _selection_names(query)
            kept = [(key, value) for key, value in query if key != "selections"]
        if not names:
            return None
        path = f"/{resource}/{target or ''}"
        return replace(
            request, path=path, query=[*kept, ("selections", ",".join(names))], fallback=None
        )
    segments = raw_path.strip("/").split("/")
    resource = segments[0]
    names = _selection_names(query)
    if resource not in _RESOURCES or len(segments) > 2 or not names:
        return None
    target = segments[1] if len(segments) == 2 and segments[1] else None
    kept = [(name, value) for name, value in query if name not in ("selections", "id")]
    if target is not None:
        kept.append(("id", target))
    return replace(
        request, path=f"/v2/{resource}", query=[*kept, ("selections", ",".join(names))], fallback=None
    )


def with_fallback(request: Request) -> Request:
    """Attach the other-version request so codes 22/23 re-plan once from typed and raw calls."""
    if request.fallback is not None or not request.expect_json:
        return request
    alternate = alternate_request(request)
    return replace(request, fallback=alternate) if alternate is not None else request


def decode(
    runtime: Runtime | AsyncRuntime,
    model: type[T],
    payload: object,
    operation: str,
    options: RequestOptions | None,
    strict: bool,
    *,
    raw: bytes | None = None,
    request: Request | None = None,
) -> T:
    return decode_response(
        model,
        payload,
        operation=operation,
        strict=strict,
        raw=raw,
        redact=lambda value: runtime.redact(value, options, request),
    )


def items_at(page: object, path: tuple[str, ...] | None) -> Sequence[object]:
    for segment in path or ():
        if isinstance(page, RootModel):
            page = page.root
        if isinstance(page, Mapping):
            page = page.get(segment)
        elif isinstance(page, BaseModel):
            field_name = next(
                (
                    name
                    for name, field in type(page).model_fields.items()
                    if (field.alias or name) == segment
                ),
                segment,
            )
            page = getattr(page, field_name, None)
        else:
            return ()
    if isinstance(page, RootModel):
        page = page.root
    if isinstance(page, Mapping):
        return tuple(page.values())
    if isinstance(page, (list, tuple)):
        return page
    return ()
