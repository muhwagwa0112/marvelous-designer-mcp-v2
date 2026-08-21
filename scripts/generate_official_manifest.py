from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from marvd_mcp.atomic import atomic_write_json  # noqa: E402

API_URL = "https://developer.marvelousdesigner.com/list.html"
OPTIONS_URL = "https://developer.marvelousdesigner.com/optiontype.html"
MODULES = ("EXPORT_API", "IMPORT_API", "PATTERN_API", "FABRIC_API", "UTILITY_API", "REST_API")
MODULE_NAMES = {name: name.lower() for name in MODULES}


def fetch(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MarvD-MCP/2"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def visible_text(raw_html: str) -> str:
    without_tags = re.sub(r"(?s)<[^>]+>", " ", raw_html)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()


def parse_functions(raw_html: str) -> dict[str, dict]:
    text = visible_text(raw_html)
    starts = {
        module: list(re.finditer(rf"\b{re.escape(module)}\b", text))[-1].start()
        for module in MODULES
    }
    parsed: dict[str, dict] = {}
    for index, module in enumerate(MODULES):
        start = starts[module]
        end = starts[MODULES[index + 1]] if index + 1 < len(MODULES) else len(text)
        if start < 0 or end <= start:
            raise RuntimeError(f"Could not locate {module} section")
        chunk = text[start:end]
        matches = list(re.finditer(r"\bdef\s+([A-Za-z_]\w*)", chunk))
        functions: dict[str, dict] = {}
        for match_index, match in enumerate(matches):
            name = match.group(1)
            signature_end = chunk.find('"""', match.start())
            if signature_end < 0:
                signature_end = (
                    matches[match_index + 1].start()
                    if match_index + 1 < len(matches)
                    else len(chunk)
                )
            block = chunk[match.start() : signature_end]
            signature = re.sub(r"\s+", " ", block.removeprefix("def ")).strip()
            doc_end = (
                matches[match_index + 1].start() if match_index + 1 < len(matches) else len(chunk)
            )
            block = chunk[match.start() : doc_end]
            brief_match = re.search(r"@brief\s+(.*?)(?:@param|@return|\"\"\"|$)", block)
            brief = brief_match.group(1).strip() if brief_match else ""
            entry = functions.setdefault(name, {"name": name, "signatures": [], "doc": brief})
            entry["signatures"].append(signature)
            if not entry["doc"] and brief:
                entry["doc"] = brief
        parsed[MODULE_NAMES[module]] = {
            "unique_functions": len(functions),
            "overload_signatures": sum(len(item["signatures"]) for item in functions.values()),
            "functions": sorted(functions.values(), key=lambda item: item["name"]),
        }
    return parsed


def parse_option_types(raw_html: str) -> list[str]:
    names = []
    for match in re.finditer(r"(?s)<h4[^>]*>(.*?)</h4>", raw_html):
        name = visible_text(match.group(1)).replace("", "").strip()
        if name and name not in names:
            names.append(name)
    return names


def main() -> int:
    output = ROOT / "src" / "marvd_mcp" / "data" / "official_api_manifest.json"
    modules = parse_functions(fetch(API_URL))
    option_types = parse_option_types(fetch(OPTIONS_URL))
    manifest = {
        "source": API_URL,
        "options_source": OPTIONS_URL,
        "fetched_at": datetime.now(UTC).isoformat(),
        "unique_functions": sum(item["unique_functions"] for item in modules.values()),
        "overload_signatures": sum(item["overload_signatures"] for item in modules.values()),
        "option_type_count": len(option_types),
        "option_types": option_types,
        "modules": modules,
    }
    atomic_write_json(output, manifest)
    print(json.dumps({key: value for key, value in manifest.items() if key != "modules"}, indent=2))
    for name, details in modules.items():
        print(
            f"{name}: {details['unique_functions']} functions, "
            f"{details['overload_signatures']} signatures"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
