"""Synchronous and asynchronous Torn developer clients."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence

from typing_extensions import Self

from ._client_support import (
    RawVersion,
    _selection_names,
    decode,
    items_at,
    operation_request,
    raw_request,
)
from ._contracts import Operation, P, R
from ._generated_calls import AsyncExactCalls, ExactCalls
from ._generated_resources import (
    AsyncCompany,
    AsyncFaction,
    AsyncForum,
    AsyncKey,
    AsyncMarket,
    AsyncProperty,
    AsyncRacing,
    AsyncTorn,
    AsyncUser,
    Company,
    Faction,
    Forum,
    Key,
    Market,
    Property,
    Racing,
    Torn,
    User,
)
from .access import operation_for_path
from .errors import ValidationError
from .planner import (
    BatchResult,
    SelectionInput,
    TargetValue,
    Version,
    decode_generic,
    execute_plan,
    execute_plan_async,
    plan_selections,
)
from .runtime import AsyncRuntime, JsonValue, Query, Request, RequestOptions, Response, Runtime


class _StrictMode:
    """Client-wide decode mode: ``RuntimeConfig.validation`` or ``TORN_VALIDATION``.

    ``strict=None`` on any call path (exact calls, facades, batches, raw typed decode, pagers) uses it.
    Assign ``client.strict = True`` to switch the default at runtime.
    """

    _strict_override: bool | None = None

    @property
    def strict(self) -> bool:
        if self._strict_override is not None:
            return self._strict_override
        return bool(getattr(self, "config").validation == "strict")

    @strict.setter
    def strict(self, value: bool) -> None:
        self._strict_override = bool(value)

    def _strictness(self, strict: bool | None) -> bool:
        return self.strict if strict is None else strict

    def _generic_result(
        self,
        operation: Operation[P, R],
        request: Request,
        response: Response,
        options: RequestOptions | None,
        strict: bool | None,
    ) -> BatchResult:
        runtime: Runtime | AsyncRuntime = self  # type: ignore[assignment]
        return decode_generic(
            operation.resource,
            operation.id,
            f"/{operation.resource}",
            _selection_names(request.query),
            response,
            strict=self._strictness(strict),
            redact=lambda text: runtime.redact(text, options, request),
        )


def _item_field(path: str, field: str | tuple[str, ...] | None) -> str | tuple[str, ...] | None:
    """Raw item iteration uses the operation's spec-known list field when the path is known."""
    if field is not None:
        return field
    known = operation_for_path(path)
    return known.item_field if known is not None else None


class TornClient(_StrictMode, Runtime, ExactCalls):
    """Typed blocking API client. Use as a context manager to close connections."""

    def openapi(self) -> Self:
        """Return the client exposing all generated exact operations."""
        return self

    def exact(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> R:
        request = operation_request(operation, params, query)
        response = self.request_response(request, options=options)
        payload = response.json() if request.expect_json else response.text()
        return decode(
            self,
            operation.response,
            payload,
            operation.id,
            options,
            self._strictness(strict),
            raw=response.body,
            request=request,
        )

    def exact_pages(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> Iterator[R]:
        if not operation.paginated:
            raise ValidationError(f"{operation.id} has no pagination contract")
        request = operation_request(operation, params, query)
        for response in self.page_responses(
            request,
            options=options,
            backwards=backwards,
            max_pages=max_pages,
        ):
            yield decode(
                self,
                operation.response,
                response.json(),
                operation.id,
                options,
                self._strictness(strict),
                raw=response.body,
                request=request,
            )

    def exact_items(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
        limit: int | None = None,
    ) -> Iterator[object]:
        if limit is not None and limit < 0:
            raise ValidationError("The item limit must be non-negative")
        if limit == 0:
            return
        for page in self.exact_pages(
            operation,
            params,
            query=query,
            options=options,
            strict=strict,
            backwards=backwards,
            max_pages=max_pages,
        ):
            for item in items_at(page, operation.item_field):
                yield item
                if limit is not None:
                    limit -= 1
                    if limit == 0:
                        return

    def exact_generic(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> BatchResult:
        """Call a generic ``/{resource}`` operation; each selection gets its own typed envelope."""
        request = operation_request(operation, params, query)
        response = self.request_response(request, options=options)
        return self._generic_result(operation, request, response, options, strict)

    def exact_generic_pages(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> Iterator[BatchResult]:
        """Pages of a generic operation, each decoded per selection."""
        if not operation.paginated:
            raise ValidationError(f"{operation.id} has no pagination contract")
        request = operation_request(operation, params, query)
        for response in self.page_responses(
            request, options=options, backwards=backwards, max_pages=max_pages
        ):
            yield self._generic_result(operation, request, response, options, strict)

    def raw_get(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
    ) -> JsonValue:
        return self.request(raw_request(path, query, version), options=options)

    def raw_typed(
        self,
        path: str,
        model: type[R],
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> R:
        request = raw_request(path, query, version)
        response = self.request_response(request, options=options)
        return decode(
            self,
            model,
            response.json(),
            path,
            options,
            self._strictness(strict),
            raw=response.body,
            request=request,
        )

    def raw_pages(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> Iterator[JsonValue]:
        return self.pages(
            raw_request(path, query, version),
            options=options,
            backwards=backwards,
            max_pages=max_pages,
        )

    def raw_items(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        field: str | tuple[str, ...] | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
        limit: int | None = None,
    ) -> Iterator[JsonValue]:
        return self.items(
            raw_request(path, query, version),
            options=options,
            field=_item_field(path, field),
            backwards=backwards,
            max_pages=max_pages,
            limit=limit,
        )

    def batch(
        self,
        resource: str,
        selections: Sequence[SelectionInput],
        *,
        id: TargetValue | None = None,
        query: Query | None = None,
        path_args: Mapping[str, TargetValue] | None = None,
        version: Version = "auto",
        force_direct: bool = False,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        typed: bool = True,
        legacy: Sequence[str] | None = None,
    ) -> BatchResult:
        """Plan and execute selections, preserving each selection's independent outcome."""
        plan = plan_selections(
            resource,
            selections,
            id=id,
            query=query,
            path_args=path_args,
            version=version,
            force_direct=force_direct,
            legacy=legacy,
        )
        return execute_plan(
            self,
            plan,
            options=options,
            typed=typed,
            strict=self._strictness(strict),
        )

    def company(self, id: TargetValue | None = None) -> Company:
        return Company(self, id=id)

    def faction(self, id: TargetValue | None = None) -> Faction:
        return Faction(self, id=id)

    def forum(self, id: TargetValue | None = None) -> Forum:
        return Forum(self, id=id)

    def key(self, id: TargetValue | None = None) -> Key:
        return Key(self, id=id)

    def market(self, id: TargetValue | None = None) -> Market:
        return Market(self, id=id)

    def property(self, id: TargetValue | None = None) -> Property:
        return Property(self, id=id)

    def racing(self, id: TargetValue | None = None) -> Racing:
        return Racing(self, id=id)

    def torn(self, id: TargetValue | None = None) -> Torn:
        return Torn(self, id=id)

    def user(self, id: TargetValue | None = None) -> User:
        return User(self, id=id)


class AsyncTornClient(_StrictMode, AsyncRuntime, AsyncExactCalls):
    """Typed asyncio API client. Use as an async context manager."""

    def openapi(self) -> Self:
        return self

    async def exact(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> R:
        request = operation_request(operation, params, query)
        response = await self.request_response(request, options=options)
        payload = response.json() if request.expect_json else response.text()
        return decode(
            self,
            operation.response,
            payload,
            operation.id,
            options,
            self._strictness(strict),
            raw=response.body,
            request=request,
        )

    async def exact_pages(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> AsyncIterator[R]:
        if not operation.paginated:
            raise ValidationError(f"{operation.id} has no pagination contract")
        request = operation_request(operation, params, query)
        async for response in self.page_responses(
            request,
            options=options,
            backwards=backwards,
            max_pages=max_pages,
        ):
            yield decode(
                self,
                operation.response,
                response.json(),
                operation.id,
                options,
                self._strictness(strict),
                raw=response.body,
                request=request,
            )

    async def exact_items(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[object]:
        if limit is not None and limit < 0:
            raise ValidationError("The item limit must be non-negative")
        if limit == 0:
            return
        async for page in self.exact_pages(
            operation,
            params,
            query=query,
            options=options,
            strict=strict,
            backwards=backwards,
            max_pages=max_pages,
        ):
            for item in items_at(page, operation.item_field):
                yield item
                if limit is not None:
                    limit -= 1
                    if limit == 0:
                        return

    async def exact_generic(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> BatchResult:
        """Call a generic ``/{resource}`` operation; each selection gets its own typed envelope."""
        request = operation_request(operation, params, query)
        response = await self.request_response(request, options=options)
        return self._generic_result(operation, request, response, options, strict)

    async def exact_generic_pages(
        self,
        operation: Operation[P, R],
        params: P | None = None,
        *,
        query: Query | None = None,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> AsyncIterator[BatchResult]:
        """Pages of a generic operation, each decoded per selection."""
        if not operation.paginated:
            raise ValidationError(f"{operation.id} has no pagination contract")
        request = operation_request(operation, params, query)
        async for response in self.page_responses(
            request, options=options, backwards=backwards, max_pages=max_pages
        ):
            yield self._generic_result(operation, request, response, options, strict)

    async def raw_get(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
    ) -> JsonValue:
        return await self.request(raw_request(path, query, version), options=options)

    async def raw_typed(
        self,
        path: str,
        model: type[R],
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        strict: bool | None = None,
    ) -> R:
        request = raw_request(path, query, version)
        response = await self.request_response(request, options=options)
        return decode(
            self,
            model,
            response.json(),
            path,
            options,
            self._strictness(strict),
            raw=response.body,
            request=request,
        )

    def raw_pages(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
    ) -> AsyncIterator[JsonValue]:
        return self.pages(
            raw_request(path, query, version),
            options=options,
            backwards=backwards,
            max_pages=max_pages,
        )

    def raw_items(
        self,
        path: str,
        query: Query | None = None,
        *,
        version: RawVersion = "v2",
        options: RequestOptions | None = None,
        field: str | tuple[str, ...] | None = None,
        backwards: bool = False,
        max_pages: int | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[JsonValue]:
        return self.items(
            raw_request(path, query, version),
            options=options,
            field=_item_field(path, field),
            backwards=backwards,
            max_pages=max_pages,
            limit=limit,
        )

    async def batch(
        self,
        resource: str,
        selections: Sequence[SelectionInput],
        *,
        id: TargetValue | None = None,
        query: Query | None = None,
        path_args: Mapping[str, TargetValue] | None = None,
        version: Version = "auto",
        force_direct: bool = False,
        options: RequestOptions | None = None,
        strict: bool | None = None,
        typed: bool = True,
        legacy: Sequence[str] | None = None,
    ) -> BatchResult:
        plan = plan_selections(
            resource,
            selections,
            id=id,
            query=query,
            path_args=path_args,
            version=version,
            force_direct=force_direct,
            legacy=legacy,
        )
        return await execute_plan_async(
            self,
            plan,
            options=options,
            typed=typed,
            strict=self._strictness(strict),
        )

    def company(self, id: TargetValue | None = None) -> AsyncCompany:
        return AsyncCompany(self, id=id)

    def faction(self, id: TargetValue | None = None) -> AsyncFaction:
        return AsyncFaction(self, id=id)

    def forum(self, id: TargetValue | None = None) -> AsyncForum:
        return AsyncForum(self, id=id)

    def key(self, id: TargetValue | None = None) -> AsyncKey:
        return AsyncKey(self, id=id)

    def market(self, id: TargetValue | None = None) -> AsyncMarket:
        return AsyncMarket(self, id=id)

    def property(self, id: TargetValue | None = None) -> AsyncProperty:
        return AsyncProperty(self, id=id)

    def racing(self, id: TargetValue | None = None) -> AsyncRacing:
        return AsyncRacing(self, id=id)

    def torn(self, id: TargetValue | None = None) -> AsyncTorn:
        return AsyncTorn(self, id=id)

    def user(self, id: TargetValue | None = None) -> AsyncUser:
        return AsyncUser(self, id=id)
