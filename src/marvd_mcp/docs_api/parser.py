"""Structure-aware documentation extraction. Reading HTML never executes examples."""

from __future__ import annotations

import ast
import hashlib
import re
from html.parser import HTMLParser
from typing import Any

from .types import parse_signature, parse_type

MODULES = ("export_api", "import_api", "pattern_api", "fabric_api", "utility_api", "rest_api")


class _Blocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.stack: list[tuple[str, str | None]] = []
        self.capture: dict | None = None
        self.level = 0
        self.ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in ("script", "style"):
            self.ignored += 1
        if tag in ("br", "hr", "img", "meta", "link", "input", "wbr"):
            if self.capture is not None and tag == "br":
                self.capture["text"] += "\n"
            return
        self.stack.append((tag, values.get("id")))
        if self.capture is None and (
            tag in ("pre", "dt", "tr", "p") or re.fullmatch(r"h[1-6]", tag)
        ):
            anchor = next((item[1] for item in reversed(self.stack) if item[1]), None)
            self.capture = {"kind": tag, "anchor": anchor, "text": ""}
            self.level = len(self.stack)
        elif self.capture is not None and tag in ("td", "th", "dd"):
            self.capture["text"] += "\t"

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.ignored = max(0, self.ignored - 1)
        position = next(
            (i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None
        )
        if position is None:
            return
        if self.capture is not None and position < self.level:
            self.capture["text"] = self.capture["text"].strip().replace("¶", "")
            self.blocks.append(self.capture)
            self.capture = None
        del self.stack[position:]

    def handle_data(self, data: str) -> None:
        if self.capture is not None and not self.ignored:
            self.capture["text"] += data


def document_blocks(raw_html: str) -> list[dict]:
    if len(raw_html.encode("utf-8")) > 16 * 1024 * 1024:
        raise ValueError("Documentation size limit exceeded")
    parser = _Blocks()
    parser.feed(raw_html)
    parser.close()
    if parser.capture is not None:
        parser.blocks.append(parser.capture)
    return parser.blocks


def _provenance(
    raw_html: str,
    source: str,
    source_kind: str,
    collected_at: str | None,
    block: dict,
    ordinal: int,
) -> dict:
    return {
        "source": source,
        "kind": source_kind,
        "anchor": block.get("anchor"),
        "block_index": ordinal,
        "collected_at": collected_at,
        "sha256": hashlib.sha256(raw_html.encode("utf-8")).hexdigest(),
    }


def parse_module_blocks(
    raw_html: str,
    *,
    source: str = "",
    source_kind: str = "api_list",
    collected_at: str | None = None,
) -> dict[str, dict]:
    """Return the existing modules/functions/signatures schema plus lossless metadata."""
    modules: dict[str, dict[str, dict]] = {}
    module: str | None = None
    heading_anchor: str | None = None
    for ordinal, block in enumerate(document_blocks(raw_html)):
        text = block["text"]
        if block["kind"].startswith("h"):
            heading = re.search(r"\b(" + "|".join(MODULES) + r")\b", text, re.IGNORECASE)
            if heading:
                module = heading.group(1).lower()
                modules.setdefault(module, {})
                heading_anchor = block.get("anchor")
            continue
        if block["kind"] not in ("pre", "dt"):
            continue
        provenance = _provenance(raw_html, source, source_kind, collected_at, block, ordinal)
        if not provenance["anchor"]:
            provenance["anchor"] = heading_anchor
        anchor_module = re.search(
            r"\b(" + "|".join(MODULES) + r")\b", block.get("anchor") or "", re.IGNORECASE
        )
        current = anchor_module.group(1).lower() if anchor_module else module
        definitions = list(re.finditer(r"(?:^|\n)\s*def\s+([A-Za-z_]\w*)", text))
        if block["kind"] == "dt" and not definitions:
            dt_match = re.match(r"(?:[\w.]+\.)?([A-Za-z_]\w*)\s*\(", text)
            if dt_match:
                definitions = [dt_match]
        for i, match in enumerate(definitions):
            body = text[
                match.start() : definitions[i + 1].start()
                if i + 1 < len(definitions)
                else len(text)
            ].strip()
            raw = re.split(r'"""|\'\'\'', body, maxsplit=1)[0].strip()
            # A dt can contain a fully qualified name, while legacy signatures do not.
            raw = re.sub(r"^(?:" + "|".join(MODULES) + r")\.", "", raw)
            parsed = parse_signature(raw)
            name = parsed.name or match.group(1)
            target = modules.setdefault(current or "unassigned", {})
            entry = target.setdefault(
                name, {"name": name, "signatures": [], "doc": "", "overloads": [], "provenance": []}
            )
            entry["signatures"].append(raw.removeprefix("def ").strip())
            entry["overloads"].append({**parsed.to_dict(), "provenance": provenance})
            entry["provenance"].append(provenance)
            brief = re.search(r"@brief\s+(.*?)(?=@param|@return|\"\"\"|$)", body, re.DOTALL)
            if brief and not entry["doc"]:
                entry["doc"] = brief.group(1).strip()
            # Preserve full narrative, including signature/return-description conflicts.
            entry.setdefault("source_blocks", []).append(body)
        if source_kind == "scenario":
            # Syntax analysis only. Calls provide existence evidence, never signatures.
            try:
                tree = ast.parse(text)
            except (SyntaxError, ValueError, RecursionError):
                modules.setdefault("unassigned", {}).setdefault(
                    f"unknown_block_{ordinal}",
                    {
                        "name": f"unknown_block_{ordinal}",
                        "signatures": [],
                        "doc": "",
                        "overloads": [],
                        "provenance": [provenance],
                        "source_blocks": [text],
                        "parse_state": "unknown",
                    },
                )
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                owner = node.func.value
                if not isinstance(owner, ast.Name) or owner.id.lower() not in MODULES:
                    continue
                entry = modules.setdefault(owner.id.lower(), {}).setdefault(
                    node.func.attr,
                    {
                        "name": node.func.attr,
                        "signatures": [],
                        "doc": "",
                        "overloads": [],
                        "provenance": [],
                        "parse_state": "unknown",
                    },
                )
                entry["provenance"].append(provenance)
                entry.setdefault("scenario_calls", []).append(ast.get_source_segment(text, node))
    return {
        name: {
            "unique_functions": len(functions),
            "overload_signatures": sum(len(f["signatures"]) for f in functions.values()),
            "functions": sorted(functions.values(), key=lambda f: f["name"]),
        }
        for name, functions in modules.items()
    }


def parse_option_fields(
    raw_html: str, *, source: str = "", collected_at: str | None = None
) -> list[dict[str, Any]]:
    """Keep type names, documented defaults, unknown rows, and their source anchors."""
    options: list[dict] = []
    current: dict | None = None
    for ordinal, block in enumerate(document_blocks(raw_html)):
        text = block["text"].strip().replace("", "")
        provenance = _provenance(raw_html, source, "option_types", collected_at, block, ordinal)
        if block["kind"] == "h4":
            name = re.sub(r"^(?:class\s+)?(?:ApiTypes\.)?", "", text).strip()
            current = {"name": name, "fields": [], "unknown_blocks": [], "provenance": provenance}
            options.append(current)
        elif current is not None and block["kind"] in ("pre", "dt", "tr"):
            for line in text.splitlines():
                if not line.strip():
                    continue
                columns = [col.strip() for col in line.split("\t") if col.strip()]
                if len(columns) >= 2 and re.fullmatch(r"[A-Za-z_]\w*", columns[0]):
                    line_to_parse = columns[0] + ": " + columns[1]
                    if len(columns) >= 3:
                        line_to_parse += " = " + columns[2]
                else:
                    line_to_parse = line.strip()
                match = re.fullmatch(
                    r"(?:[\w.]+\.)?([A-Za-z_]\w*)\s*:\s*(.+?)(?:\s*=\s*(.*))?", line_to_parse
                )
                if not match:
                    current["unknown_blocks"].append({"raw": line, "provenance": provenance})
                    continue
                name, annotation, default = match.groups()
                current["fields"].append(
                    {
                        "name": name,
                        "type": parse_type(annotation).to_dict(),
                        "documented_default": default,
                        "runtime_default_observed": False,
                        "raw": line,
                        "provenance": provenance,
                    }
                )
    return options
