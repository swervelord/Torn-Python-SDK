"""Typing-gap report: list every generated field that stays untyped JSON.

The report is written to spec/typing-report.json by ``scripts/generate.py`` and checked by
``scripts/generate.py --check``. This command prints a summary and can check or refresh just the report.

    python scripts/typing_report.py           # print the summary
    python scripts/typing_report.py --write   # refresh spec/typing-report.json
    python scripts/typing_report.py --check   # fail if it is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate  # noqa: E402

REPORT = generate.SPEC / "typing-report.json"


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="fail if spec/typing-report.json is stale")
    mode.add_argument("--write", action="store_true", help="refresh spec/typing-report.json")
    args = cli.parse_args()
    text = generate.generate()[REPORT]
    if args.check:
        if not REPORT.exists() or REPORT.read_bytes() != text.encode("utf-8"):
            print(f"Generated file has drifted: {REPORT.relative_to(generate.ROOT)}")
            return 1
        return 0
    if args.write:
        REPORT.write_bytes(text.encode("utf-8"))
    report = json.loads(text)
    print(f"Torn OpenAPI {report['spec_version']}")
    for section in ("models", "compatibility"):
        print(f"{section}: {report[section]['count']} untyped JSON fields or aliases")
        for entry in report[section]["untyped"]:
            where = entry["model"] + (f".{entry['field']}" if "field" in entry else "")
            print(f"  {where}: {entry['type']} ({entry['reason']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
