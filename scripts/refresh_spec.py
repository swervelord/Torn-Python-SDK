"""Pin a Torn OpenAPI document: spec/openapi-<version>.json plus its spec/provenance.json entry.

The source is a local file or an https URL (default: the official document). The bytes are stored unchanged, so
the recorded sha256 is the digest of what Torn served. The new document replaces the previously pinned one (the
old file is deleted; version control keeps it). Afterwards run ``python scripts/generate.py`` and review the
generated diff.

    python scripts/refresh_spec.py path/to/openapi.json --retrieved 2026-11-29
    python scripts/refresh_spec.py https://www.torn.com/swagger/openapi.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec"
OFFICIAL_URL = "https://www.torn.com/swagger/openapi.json"
MAX_BYTES = 32 * 1024 * 1024


def fetch(source: str) -> bytes:
    if source.startswith("https://"):
        request = urllib.request.Request(source, headers={"User-Agent": "torn-sdk-spec-refresh"})
        with urllib.request.urlopen(request, timeout=45) as response:  # noqa: S310 - https only
            data: bytes = response.read(MAX_BYTES + 1)
    elif "://" in source:
        raise SystemExit("Only https URLs or local files are accepted")
    else:
        data = Path(source).read_bytes()
    if len(data) > MAX_BYTES:
        raise SystemExit("The OpenAPI document exceeds 32 MiB")
    return data


def snapshot(data: bytes, retrieved: str) -> dict[str, Any]:
    document = json.loads(data)
    version = document.get("info", {}).get("version")
    if not isinstance(version, str) or not version:
        raise SystemExit("The document has no info.version")
    operations = sum("get" in methods for methods in document["paths"].values())
    return {
        "version": version,
        "file": f"spec/openapi-{version}.json",
        "sha256": hashlib.sha256(data).hexdigest(),
        "retrieved_date": retrieved,
        "operations": operations,
        "schemas": len(document["components"]["schemas"]),
    }


def pin(data: bytes, retrieved: str, *, force: bool = False) -> dict[str, Any]:
    entry = snapshot(data, retrieved)
    target = ROOT / entry["file"]
    if target.exists() and target.read_bytes() != data and not force:
        raise SystemExit(f"{entry['file']} exists with different bytes; pass --force to replace it")
    target.write_bytes(data)
    provenance_path = SPEC / "provenance.json"
    provenance = json.loads(provenance_path.read_bytes())
    for previous in provenance["snapshots"]:
        if previous["file"] != entry["file"]:
            (ROOT / previous["file"]).unlink(missing_ok=True)
    provenance["snapshots"] = [entry]
    provenance_path.write_bytes((json.dumps(provenance, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return entry


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_argument("source", nargs="?", default=OFFICIAL_URL, help="local file or https URL")
    cli.add_argument(
        "--retrieved",
        default=datetime.now(timezone.utc).date().isoformat(),
        help="retrieval date recorded in provenance (YYYY-MM-DD, default today in UTC)",
    )
    cli.add_argument("--force", action="store_true", help="replace an existing snapshot of the same version")
    args = cli.parse_args()
    entry = pin(fetch(args.source), args.retrieved, force=args.force)
    print(
        f"Pinned Torn OpenAPI {entry['version']} ({entry['operations']} operations, "
        f"{entry['schemas']} schemas) sha256 {entry['sha256']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
