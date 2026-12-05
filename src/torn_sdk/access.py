"""Operation lookup and access levels.

Look up an exact operation by id or by request path, read its access level, pagination flag and upstream
stability, and compute the key access a selection request needs. Everything is embedded; no files are read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType

from ._contracts import Operation
from ._model import RequestParams
from ._routing import V1_CATALOG as _V1_PAIRS
from .errors import AccessLevel
from .operations import OPERATIONS
from .selections import SELECTIONS

ACCESS_ORDER: tuple[AccessLevel, ...] = ("public", "minimal", "limited", "full", "custom")
_RANK = {level: rank for rank, level in enumerate(ACCESS_ORDER[:-1])}
AnyOperation = Operation[RequestParams, object]


def operation(operation_id: str) -> AnyOperation | None:
    """The exact operation with this OpenAPI ``operationId``, if the pinned spec has it."""
    return OPERATIONS.get(operation_id)


@lru_cache(maxsize=None)
def _templates() -> tuple[tuple[re.Pattern[str], AnyOperation], ...]:
    entries = []
    for entry in OPERATIONS.values():
        placeholders = entry.path.count("{")
        pattern = re.sub(r"\\\{[^/]+?\\\}", "[^/]+", re.escape(entry.path))
        entries.append((placeholders, entry.path.count("/"), re.compile(pattern + r"/?"), entry))
    # Literal segments win over placeholders (``/user/bazaar`` before ``/user/{id}``).
    entries.sort(key=lambda item: (item[0], -item[1]))
    return tuple((pattern, entry) for _, _, pattern, entry in entries)


def operation_for_path(path: str) -> AnyOperation | None:
    """The v2 operation whose path template matches ``path`` (``/v2`` prefix and query string optional)."""
    clean = path.split("?", 1)[0].split("#", 1)[0]
    if clean.startswith("/v2/"):
        clean = clean[3:]
    clean = "/" + clean.strip("/")
    return next((entry for pattern, entry in _templates() if pattern.fullmatch(clean)), None)


def access_level(operation_id: str) -> AccessLevel | None:
    """The documented key access level of an operation (``access-levels.json``)."""
    entry = operation(operation_id)
    return entry.access if entry is not None else None


def selection_access(resource: str, name: str) -> AccessLevel | None:
    """The least privileged access level of a known selection, ``None`` when unknown."""
    selection = SELECTIONS.get((resource.strip().lower(), name.strip().lower()))
    return selection.access if selection is not None else None


def required_access(resource: str, selections: Iterable[str]) -> AccessLevel | None:
    """The access a request for these selections needs: the highest known level.

    ``custom`` and unknown selections are skipped; they never disable the check for the others.
    """
    levels = [
        level
        for name in selections
        if (level := selection_access(resource, name)) is not None and level in _RANK
    ]
    return max(levels, key=_RANK.__getitem__, default=None)


def satisfies(have: AccessLevel | None, required: AccessLevel | None) -> bool:
    """Whether a key of level ``have`` can call something that requires ``required`` (unknown passes)."""
    if have is None or required is None or required not in _RANK or have not in _RANK:
        return True
    return _RANK[have] >= _RANK[required]


@dataclass(frozen=True)
class V1Catalog:
    """The v1 selection names the SDK routes to API v1 (a compatibility promise; v1 has no published spec)."""

    selections: Mapping[str, tuple[str, ...]]

    def contains(self, resource: str, name: str) -> bool:
        return name.strip().lower() in self.selections.get(resource.strip().lower(), ())

    def names(self, resource: str) -> tuple[str, ...]:
        return self.selections.get(resource.strip().lower(), ())

    def __len__(self) -> int:
        return sum(len(names) for names in self.selections.values())


def _catalog() -> V1Catalog:
    grouped: dict[str, list[str]] = {}
    for resource, name in sorted(_V1_PAIRS):
        grouped.setdefault(resource, []).append(name)
    return V1Catalog(MappingProxyType({resource: tuple(names) for resource, names in grouped.items()}))


V1_CATALOG = _catalog()

__all__ = [
    "ACCESS_ORDER",
    "V1_CATALOG",
    "V1Catalog",
    "access_level",
    "operation",
    "operation_for_path",
    "required_access",
    "satisfies",
    "selection_access",
]
