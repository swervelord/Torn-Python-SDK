"""Derive spec/routing-manifest.json from the pinned official OpenAPI document.

Selection names come from each ``<Resource>SelectionName`` enum plus exact
``/<resource>/<name>`` path tails and the reviewed legacy names in spec/routing-overrides.json. A selection can be
combined on the v2 generic endpoint when it is in the enum and one of its exact responses is a branch of the
generic response. ``oneOf`` bodies use their first (default) branch. Standalone comes from the endpoint
description, CSV from the content type, and legacy from the absence of an exact v2 endpoint.

No network access. ``--check`` fails when the checked-in manifest differs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec"
MANIFEST = SPEC / "routing-manifest.json"
RESOURCES = ("company", "faction", "forum", "key", "market", "property", "racing", "torn", "user")
DERIVATION = (
    "Selection enums plus exact endpoint path tails; generic support requires response schema membership in "
    "generic anyOf. Standalone from endpoint description. CSV from content type. Legacy only for enum "
    "selections without exact v2 endpoint."
)
# Fixed typed helper aliases exposed beside the capabilities (company.detail, torn.stock).
FIXED_TYPED_ALIASES = 2
Json = dict[str, Any]


def _exported(name: str) -> str:
    return name[:1].upper() + name[1:]


def _refs(value: object, out: set[str]) -> None:
    if isinstance(value, dict):
        reference = value.get("$ref")
        if isinstance(reference, str):
            out.add(reference.removeprefix("#/components/schemas/"))
        for child in value.values():
            _refs(child, out)
    elif isinstance(value, list):
        for child in value:
            _refs(child, out)


def _enum_names(schema: object, out: set[str]) -> None:
    if not isinstance(schema, dict):
        return
    for value in schema.get("enum", ()):
        if isinstance(value, str):
            out.add(value)
    for key in ("oneOf", "anyOf"):
        for branch in schema.get(key, ()):
            _enum_names(branch, out)


def _endpoint(path: str, operation: Json, parameters: Json) -> Json:
    required: list[str] = []
    query: list[str] = []
    for parameter in operation.get("parameters", ()):
        reference = parameter.get("$ref")
        if isinstance(reference, str):
            parameter = parameters[reference.removeprefix("#/components/parameters/")]
        if parameter.get("in") == "path":
            required.append(parameter["name"])
        elif parameter.get("in") == "query":
            query.append(parameter["name"])
    content = operation.get("responses", {}).get("200", {}).get("content", {})
    schema = content.get("application/json", {}).get("schema", {})
    if schema.get("oneOf"):
        # A body chosen by a query parameter (user/honors, user/medals by cat): the selection without that
        # parameter returns the first, documented default branch.
        schema = schema["oneOf"][0]
    return {
        "id": operation.get("operationId", ""),
        "path": path,
        "parameters": sorted(query) or None,
        "required": sorted(required) or None,
        "schema": str(schema.get("$ref", "")).removeprefix("#/components/schemas/"),
    }


def manifest(spec: Json, overrides: Json, v1: Json) -> Json:
    """Return the routing manifest for one OpenAPI document."""
    paths: Json = spec["paths"]
    schemas: Json = spec["components"]["schemas"]
    parameters: Json = spec["components"].get("parameters", {})
    aliases: dict[str, str] = overrides.get("generic_only_responses", {})
    legacy_names: dict[str, list[str]] = overrides.get("legacy_selections", {})
    capabilities: list[Json] = []
    for resource in RESOURCES:
        generic_operation = paths.get(f"/{resource}", {}).get("get", {})
        generic_endpoint = _endpoint(f"/{resource}", generic_operation, parameters)
        in_enum: set[str] = set()
        _enum_names(schemas.get(f"{_exported(resource)}SelectionName"), in_enum)
        names = set(in_enum) | set(legacy_names.get(resource, ()))
        generic_refs: set[str] = set()
        _refs(generic_operation.get("responses", {}).get("200"), generic_refs)
        by_name: dict[str, list[Json]] = {}
        standalone: set[str] = set()
        csv: set[str] = set()
        for path, methods in paths.items():
            if not path.startswith(f"/{resource}/"):
                continue
            name = path.rsplit("/", 1)[1].lower()
            operation = methods.get("get")
            if name.startswith("{") or not operation:
                continue
            names.add(name)
            by_name.setdefault(name, []).append(_endpoint(path, operation, parameters))
            if "standalone" in str(operation.get("description", "")).lower():
                standalone.add(name)
            if "text/csv" in operation.get("responses", {}).get("200", {}).get("content", {}):
                csv.add(name)
        for key, schema in aliases.items():
            if key.startswith(f"{resource}/"):
                by_name[key.removeprefix(f"{resource}/")] = [{**generic_endpoint, "schema": schema}]
        for name in sorted(names):
            endpoints = sorted(by_name.get(name, ()), key=lambda endpoint: endpoint["path"])
            combinable = name in in_enum and any(endpoint["schema"] in generic_refs for endpoint in endpoints)
            capabilities.append({
                "resource": resource,
                "name": name,
                "generic": combinable and name not in standalone,
                "standalone": name in standalone,
                "legacy": not endpoints,
                "csv": name in csv,
                "endpoints": endpoints or None,
            })
    catalog = []
    for resource in RESOURCES:
        for name in sorted(v1["resources"].get(resource, ())):
            only = not any(
                entry["resource"] == resource and entry["name"] == name and not entry["legacy"]
                for entry in capabilities
            )
            catalog.append({"resource": resource, "name": name, "legacy_only": only})
    renamed = len(overrides.get("renamed_selections", {}))
    csv_count = sum(entry["csv"] for entry in capabilities)
    return {
        "capabilities": capabilities,
        "derivation": DERIVATION,
        "raw_helpers": len(capabilities) - csv_count + renamed,
        "source": "https://www.torn.com/swagger/openapi.json",
        "typed_helpers": len(capabilities) + FIXED_TYPED_ALIASES + renamed,
        "v1_catalog": catalog,
        "v1_evidence": v1["evidence"],
        "version": spec["info"]["version"],
    }


def render(document: Json) -> bytes:
    """Serialize like Go's json.MarshalIndent (two spaces, HTML-safe escapes, trailing newline)."""
    text = json.dumps(document, indent=2, ensure_ascii=False)
    for raw, escaped in (("&", "\\u0026"), ("<", "\\u003c"), (">", "\\u003e")):
        text = text.replace(raw, escaped)
    return (text + "\n").encode("utf-8")


def build(spec_file: Path | None = None) -> bytes:
    if spec_file is None:
        provenance = json.loads((SPEC / "provenance.json").read_bytes())
        spec_file = ROOT / provenance["snapshots"][0]["file"]
    spec = json.loads(spec_file.read_bytes())
    overrides = json.loads((SPEC / "routing-overrides.json").read_bytes())
    v1 = json.loads((SPEC / "v1-catalog.json").read_bytes())
    return render(manifest(spec, overrides, v1))


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_argument("--check", action="store_true", help="fail if the manifest differs")
    cli.add_argument("--spec", type=Path, help="OpenAPI file (default: the latest pinned snapshot)")
    cli.add_argument("--output", type=Path, default=MANIFEST)
    args = cli.parse_args()
    data = build(args.spec)
    if args.check:
        if not args.output.exists() or args.output.read_bytes() != data:
            print(f"Generated file has drifted: {args.output}")
            return 1
        return 0
    args.output.write_bytes(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
