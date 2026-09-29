"""Explicit official-doc update; importing this module never fetches or probes MD."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from marvd_mcp.atomic import atomic_write_bytes  # noqa: E402
from marvd_mcp.docs_api import (  # noqa: E402
    document_blocks,
    parse_module_blocks,
    parse_option_fields,
)
from marvd_mcp.shared.codec import canonical_bytes  # noqa: E402

API_URL = "https://developer.marvelousdesigner.com/list.html"
OPTIONS_URL = "https://developer.marvelousdesigner.com/optiontype.html"
SCENARIO_URL = "https://developer.marvelousdesigner.com/scenario.html"
CHANGELOG_URL = "https://developer.marvelousdesigner.com/changelog.html"


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "MarvD-MCP-doc-update/3"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("Documentation size limit exceeded")
    return data.decode("utf-8")


def parse_functions(raw_html: str) -> dict[str, dict]:
    """Legacy entry point delegates to the single structure-aware parser."""
    return parse_module_blocks(raw_html, source=API_URL)


def parse_option_types(raw_html: str) -> list[str]:
    return list(dict.fromkeys(item["name"] for item in parse_option_fields(raw_html)))


def build_manifest(documents: dict[str, str], *, collected_at: str) -> dict:
    sources = {
        "api_list": API_URL,
        "option_types": OPTIONS_URL,
        "scenario": SCENARIO_URL,
        "changelog": CHANGELOG_URL,
    }
    source_records = [
        {
            "kind": kind,
            "source": url,
            "collected_at": collected_at,
            "sha256": hashlib.sha256(documents[kind].encode("utf-8")).hexdigest(),
        }
        for kind, url in sources.items()
    ]
    modules = parse_module_blocks(documents["api_list"], source=API_URL, collected_at=collected_at)
    scenario = parse_module_blocks(
        documents["scenario"],
        source=SCENARIO_URL,
        source_kind="scenario",
        collected_at=collected_at,
    )
    for name, details in scenario.items():
        target = modules.setdefault(name, {"functions": []})
        by_name = {f["name"]: f for f in target["functions"]}
        for entry in details["functions"]:
            if entry["name"] not in by_name:
                target["functions"].append(entry)
            else:
                existing = by_name[entry["name"]]
                for key in (
                    "signatures",
                    "overloads",
                    "provenance",
                    "scenario_calls",
                    "source_blocks",
                ):
                    existing.setdefault(key, []).extend(entry.get(key, []))
    for details in modules.values():
        details["functions"].sort(key=lambda f: f["name"])
        details["unique_functions"] = len(details["functions"])
        details["overload_signatures"] = sum(len(f["signatures"]) for f in details["functions"])
    options = parse_option_fields(
        documents["option_types"], source=OPTIONS_URL, collected_at=collected_at
    )
    option_names = list(dict.fromkeys(item["name"] for item in options))
    return {
        "schema_version": 2,
        "source": API_URL,
        "options_source": OPTIONS_URL,
        "fetched_at": collected_at,
        "source_sha256": source_records[0]["sha256"],
        "source_documents": source_records,
        "modules": modules,
        "option_types": option_names,
        "option_type_contracts": options,
        "option_type_count": len(option_names),
        "changelog_blocks": document_blocks(documents["changelog"]),
        "unique_functions": sum(m["unique_functions"] for m in modules.values()),
        "overload_signatures": sum(m["overload_signatures"] for m in modules.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update", action="store_true", help="explicitly fetch official documentation"
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "src/marvd_mcp/data/official_api_manifest.json"
    )
    args = parser.parse_args(argv)
    if not args.update:
        parser.error("Documentation fetching requires --update")
    collected_at = datetime.now(UTC).isoformat()
    documents = {
        "api_list": fetch(API_URL),
        "option_types": fetch(OPTIONS_URL),
        "scenario": fetch(SCENARIO_URL),
        "changelog": fetch(CHANGELOG_URL),
    }
    manifest = build_manifest(documents, collected_at=collected_at)
    source_root = args.output.parent / "official_sources"
    for source in manifest["source_documents"]:
        path = source_root / (source["sha256"] + ".html")
        atomic_write_bytes(path, documents[source["kind"]].encode("utf-8"))
        source["raw_file"] = "official_sources/" + path.name
    atomic_write_bytes(args.output, canonical_bytes(manifest))
    print(
        json.dumps(
            {
                "output": str(args.output),
                "sources": manifest["source_documents"],
                "runtime_probed": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
