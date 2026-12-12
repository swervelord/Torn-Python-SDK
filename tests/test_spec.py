"""The pinned Torn OpenAPI document, the generators, the public inventory and packaging."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import warnings
from pathlib import Path
from types import ModuleType

import pytest

import torn_sdk
from torn_sdk import (
    OPERATION_COUNT,
    OPERATIONS,
    SCHEMA_COUNT,
    SDK_VERSION,
    SELECTIONS,
    SPEC_SHA256,
    SPEC_VERSION,
    compatibility,
    models,
    operations,
)
from torn_sdk._model import decode_payload
from torn_sdk.runtime import RuntimeConfig
from torn_sdk.testing import json_response, mock_sdk

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec"
FIXTURES = ROOT / "tests" / "fixtures" / "recorded"
ITEMSTATS = {
    "itemstats": [{
        "id": 247, "uid": 123456, "name": "Katana", "type": "Weapon", "sub_type": "Slashing",
        "stats": [{"id": 1, "title": "Damage", "value": 60}],
    }]
}
RESOURCES = ("company", "faction", "forum", "key", "market", "property", "racing", "torn", "user")


def _script(name: str) -> ModuleType:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(ROOT / "scripts"))


def test_pinned_spec_is_6_24_1_with_its_published_digest() -> None:
    provenance = json.loads((SPEC / "provenance.json").read_bytes())
    current = provenance["snapshots"][0]
    assert SPEC_VERSION == current["version"] == "6.24.1"
    digest = "52bf2ba3d46a1dc569e2f5779fc31f1b719cd5d88f1ef980476eff79606623f8"
    assert SPEC_SHA256 == current["sha256"] == digest
    assert hashlib.sha256((SPEC / "openapi-6.24.1.json").read_bytes()).hexdigest() == digest
    assert (OPERATION_COUNT, SCHEMA_COUNT) == (250, 786) == (current["operations"], current["schemas"])
    assert len(provenance["snapshots"]) == 1
    assert sorted(path.name for path in SPEC.glob("openapi-*.json")) == ["openapi-6.24.1.json"]


def test_refresh_tool_records_the_same_provenance_as_the_pin() -> None:
    refresh = _script("refresh_spec")
    entry = refresh.snapshot((SPEC / "openapi-6.24.1.json").read_bytes(), "2026-12-12")
    assert entry == json.loads((SPEC / "provenance.json").read_bytes())["snapshots"][0]


def test_routing_generator_reproduces_the_checked_in_manifest() -> None:
    routing = _script("generate_routing")
    assert routing.build() == (SPEC / "routing-manifest.json").read_bytes()
    manifest = json.loads(routing.build())
    assert manifest["version"] == "6.24.1"
    assert len(manifest["capabilities"]) == 213
    assert any(
        entry["resource"] == "torn" and entry["name"] == "rankedwartemplates" and entry["generic"]
        for entry in manifest["capabilities"]
    )


def test_generators_have_no_drift() -> None:
    generate = _script("generate")
    for path, output in generate.generate().items():
        assert path.read_bytes() == output.encode("utf-8"), path


def test_spec_overrides_use_the_supported_change_kinds() -> None:
    """Spec corrections come only from spec/shared/spec-overrides.json."""
    changes = {entry["change"] for entry in json.loads((SPEC / "shared/spec-overrides.json").read_bytes())["overrides"]}
    assert changes == {"wire_name", "type", "optional"}


@pytest.mark.parametrize("strict", [False, True])
def test_item_stats_live_shape_decodes_in_tolerant_and_strict_mode(strict: bool) -> None:
    payload = decode_payload(models.TornItemStatsResponse, ITEMSTATS, strict=strict)
    assert payload.itemstats[0].name == "Katana"
    assert payload.itemdetails is payload.itemstats
    assert payload.model_dump(mode="json", by_alias=True) == ITEMSTATS
    sdk, mock = mock_sdk([json_response(ITEMSTATS)], config=RuntimeConfig(jitter=False, validation="strict"))
    with sdk:
        typed = sdk.get_torn_item_stats(operations.GetTornItemStatsParams(ids=[247]))
    assert typed.itemstats[0].stats[0].value == 60
    mock.assert_done()


def test_ranked_war_templates_endpoint_and_helper() -> None:
    # recorded live from GET /v2/torn/rankedwartemplates on 2026-12-04 (public data).
    body = json.loads((FIXTURES / "torn_rankedwartemplates.json").read_text(encoding="utf-8"))
    assert OPERATIONS["getTornRankedWarTemplates"].access == "public"
    assert SELECTIONS[("torn", "rankedwartemplates")].access == "public"
    assert "rankedwartemplates" in models.TornSelectionName.known_values()
    sdk, mock = mock_sdk([json_response(body), json_response(body)])
    with sdk:
        exact = sdk.get_torn_ranked_war_templates()
        helper = sdk.torn().rankedwartemplates()
    assert exact.rankedwartemplates.rules[0].name == "50% Reduced score requirement"
    assert helper.rankedwartemplates.modes[0].description is None
    mock.expect_request(0, "/v2/torn/rankedwartemplates")
    mock.expect_request(1, "/v2/torn", query={"selections": "rankedwartemplates"})


def test_access_and_parameter_changes() -> None:
    assert [OPERATIONS[name].access for name in ("getMyGym", "getMyItemModsInformation", "getMyPerks")] == [
        "minimal", "minimal", "minimal"
    ]
    assert OPERATIONS["getTornHalloween"].access == "public"
    assert operations.GetMyInventoryParams.model_fields["cat"].is_required()
    assert operations.GetUserDisplayCaseParams(id="123456789012345678").id == "123456789012345678"


def test_renamed_and_fixed_fields() -> None:
    record = decode_payload(models.UserCrimeDetailsBootlegging, {
        "online_store": {"earnings": 1, "visits": 2, "customers": 3, "sales": 4},
        "dvd_sales": {name: 0 for name in (
            "action", "comedy", "drama", "fantasy", "horror", "romance", "thriller", "sci_fi"
        )} | {"total": 0, "earnings": 0},
        "dvds_copied": 9,
    })
    assert record.dvds_copied == 9
    assert not hasattr(record, "dvd_copies")
    enum = models.FactionTerritoryWarsCategoryEnum
    assert enum("finished").is_known
    old = decode_payload(enum, "finsihed")
    assert not old.is_known and old.value == "finsihed"


def test_compatibility_extra_catch_all_decodes_real_trade_items() -> None:
    """The source's ``extra`` map is the unmodeled-properties catch-all, not a required wire field."""
    for model in (
        compatibility.TradeMoneyItem, compatibility.TradeCompanyItem, compatibility.TradeFactionItem,
        compatibility.TradeInventoryItem, compatibility.TradeNapItem, compatibility.TradePropertyItem,
        compatibility.UnknownTradeItem, compatibility.UnknownUserCompetition,
        compatibility.UnknownUserEmployment, compatibility.FactionUnknownWarfareEntry,
    ):
        assert "extra" not in model.model_fields, model
    item = compatibility.TradeMoneyItem.model_validate({"user_id": 1, "details": {"amount": 5}, "future": 2})
    assert item.extra == {"future": 2}
    source = (ROOT / "src/torn_sdk/compatibility.py").read_text(encoding="utf-8")
    assert "| None | None" not in source


def test_typing_report_lists_exactly_the_spec_only_escapes() -> None:
    """Every untyped field in the report has no schema in the spec or is a documented open map."""
    report = json.loads((SPEC / "typing-report.json").read_bytes())
    assert report["spec_version"] == SPEC_VERSION
    schemas = json.loads((SPEC / "openapi-6.24.1.json").read_bytes())["components"]["schemas"]
    for entry in report["models"]["untyped"]:
        schema = schemas[entry["model"]]
        if "field" in entry:
            schema = schema.get("properties", {}).get(entry["wire_name"], {})
        typed = {key: value for key, value in schema.items() if key not in ("description", "deprecated")}
        assert not typed.get("properties") and not typed.get("$ref"), entry
    assert {(entry["model"], entry["field"]) for entry in report["models"]["untyped"]} == {
        ("UserLog", "data"), ("UserLog", "params"),
    }
    assert report["compatibility"]["count"] == len(report["compatibility"]["untyped"])


def test_readme_numbers_and_versions_match_the_generated_inventory() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    manifest = json.loads((SPEC / "routing-manifest.json").read_bytes())
    overrides = json.loads((SPEC / "routing-overrides.json").read_bytes())
    numbers = {
        "exact operations": len(OPERATIONS),
        "component schemas": SCHEMA_COUNT,
        "selection helpers": len(manifest["capabilities"]) + len(overrides["renamed_selections"]),
        "paginated operations": sum(op.paginated for op in OPERATIONS.values()),
        "CSV operations": sum(op.media_type == "text/csv" for op in OPERATIONS.values()),
    }
    assert numbers == {
        "exact operations": 250, "component schemas": 786, "selection helpers": 215,
        "paginated operations": 72, "CSV operations": 3,
    }
    for label, value in numbers.items():
        assert re.search(rf"\*\*{value} {re.escape(label)}\*\*", readme), label
    assert f"Torn API v2 **{SPEC_VERSION}**" in readme
    assert f"@v{SDK_VERSION}" in readme
    assert f"Torn-Python-SDK/{SDK_VERSION}" in readme
    for old in re.findall(r"\d+\.\d+\.\d+", readme):
        assert old in (SDK_VERSION, SPEC_VERSION), old


def test_readme_python_snippets_compile() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    snippets = re.findall(r"```python\n(.*?)```", readme, flags=re.S)
    assert len(snippets) >= 10
    for index, snippet in enumerate(snippets):
        compile(snippet, f"README.md snippet {index}", "exec")


def test_every_facade_has_all_capability_helpers_with_matching_sync_and_async_signatures() -> None:
    """213 routing selections + 2 renamed-selection aliases callable on each facade, sync == async."""
    from torn_sdk import _generated_resources as facades

    manifest = json.loads((SPEC / "routing-manifest.json").read_bytes())
    overrides = json.loads((SPEC / "routing-overrides.json").read_bytes())
    names = [(entry["resource"], entry["name"]) for entry in manifest["capabilities"]]
    names += [tuple(key.split("/")) for key in overrides["renamed_selections"]]
    assert len(names) == 215
    for resource, name in names:
        sync = getattr(facades, resource.capitalize())
        asynchronous = getattr(facades, f"Async{resource.capitalize()}")
        attr = name if name not in {"select", "batch", "execute", "plan", "raw"} else f"{name}_"
        assert callable(getattr(sync, attr)) and callable(getattr(asynchronous, attr)), (resource, name)
    for resource in RESOURCES:
        sync = getattr(facades, resource.capitalize())
        asynchronous = getattr(facades, f"Async{resource.capitalize()}")
        public = {name for name in dir(sync) if not name.startswith("_")}
        assert public == {name for name in dir(asynchronous) if not name.startswith("_")}
        for name in public:
            import inspect

            left, right = getattr(sync, name), getattr(asynchronous, name)
            if callable(left):
                assert inspect.signature(left) == inspect.signature(right), (resource, name)


def test_sync_and_async_clients_expose_identical_surfaces() -> None:
    import inspect

    from torn_sdk import AsyncTornClient, TornClient

    sync = {name for name in dir(TornClient) if not name.startswith("_")}
    asynchronous = {name for name in dir(AsyncTornClient) if not name.startswith("_")}
    assert sync - {"close", "__enter__"} == asynchronous - {"aclose"}
    for name in sync & asynchronous:
        left, right = getattr(TornClient, name), getattr(AsyncTornClient, name)
        if inspect.isfunction(left) and inspect.isfunction(right):
            assert list(inspect.signature(left).parameters) == list(inspect.signature(right).parameters), name


def test_packaging_metadata() -> None:
    """The sdist leaves out repository-only folders, package-data globs match, UA carries the version."""
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    for folder in ("examples", "scripts", "spec", "tests"):
        assert f"prune {folder}" in manifest
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{SDK_VERSION}"' in pyproject
    assert "socks" not in pyproject  # No proxy support
    for pattern in re.findall(r'torn_sdk = \[(.*?)\]', pyproject)[0].split(","):
        assert list((ROOT / "src/torn_sdk").glob(pattern.strip().strip('"'))), pattern
    assert RuntimeConfig().user_agent == f"Torn-Python-SDK/{SDK_VERSION}"
    assert SDK_VERSION == torn_sdk.__version__ == "1.1.0"


def test_renamed_selection_aliases_send_the_new_name_without_warnings() -> None:
    sdk, mock = mock_sdk([json_response({"dirtybombs": []}), json_response({"itemmods": []})])
    with sdk, warnings.catch_warnings():
        warnings.simplefilter("error")
        sdk.faction().dirtbombs_raw()
        sdk.user().itemmod_raw()
    mock.assert_query(0, {"selections": "dirtybombs"})
    mock.assert_query(1, {"selections": "itemmods"})
    from torn_sdk import _generated_resources as facades

    for removed in ("factionbalance", "factionbalance_raw"):
        assert not hasattr(facades.User, removed) and not hasattr(facades.AsyncUser, removed)
    assert not hasattr(torn_sdk.errors, "APIError") and not hasattr(torn_sdk.errors, "HTTPError")
