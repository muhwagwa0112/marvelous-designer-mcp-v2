"""resolve explicit sampled design assets before batch approval.

An adapter ID and two endpoints do not define a curve. This concrete adapter
accepts a source file that DECLARES a polyline; it never guesses a smooth curve
or calls a point array proof of approximation accuracy. Sewing intervals,
notches, openings and seam folds are remapped together.
"""

import hashlib
import json
import math
from pathlib import Path

from marvd_mcp.artifacts.paths import checked_path
from marvd_mcp.garment_specs import GarmentSpecV1
from marvd_mcp.qualified_phase_program import require
from marvd_mcp.shared.codec import digest


def lower_sampled_design(spec, *, curve_assets, approved_source_roots):
    value = spec.model_dump(mode="json")
    original_sha256 = digest(value)
    maps, sources = {}, []
    for panel in value["panels"]:
        paths = [("outline", panel["outline"])] + [
            (shape["id"], shape["contour"]) for shape in panel["internal_shapes"]
        ]
        for shape_id, contour in paths:
            lowered, occupied = [], {edge["id"] for edge in contour["segments"]}
            for edge in contour["segments"]:
                key = (panel["id"], shape_id, edge["id"])
                if edge["kind"] != "host_sampled":
                    maps[key] = [(edge["id"], 0.0, 1.0)]
                    lowered.append(edge)
                    continue
                source = curve_assets[edge["sampling_adapter"]]
                path = checked_path(
                    Path(source["path"]), tuple(Path(p).resolve() for p in approved_source_roots)
                )
                raw = path.read_bytes()
                require(
                    len(raw) <= 16 * 1024 * 1024
                    and hashlib.sha256(raw).hexdigest() == source["sha256"],
                    "SAMPLED_DESIGN_ASSET_CHANGED",
                )
                document = json.loads(raw)
                require(
                    document.get("contract") == "declared_polyline_mm_v1",
                    "SAMPLED_CURVE_MEANING_UNSPECIFIED",
                )
                points = document["curves"][edge["id"]]
                require(
                    type(points) is list
                    and 2 <= len(points) <= 4096
                    and all(
                        type(p) is list
                        and len(p) == 2
                        and all(type(v) in (int, float) and math.isfinite(v) for v in p)
                        for p in points
                    )
                    and points[0] == [edge["start"]["x"], edge["start"]["y"]]
                    and points[-1] == [edge["end"]["x"], edge["end"]["y"]],
                    "SAMPLED_DESIGN_ENDPOINT_OR_POINT_INVALID",
                )
                lengths = [math.dist(a, b) for a, b in zip(points, points[1:], strict=False)]
                require(all(length > 0 for length in lengths), "SAMPLED_ZERO_LENGTH_EDGE")
                total, cumulative = sum(lengths), 0.0
                mapping = []
                for ordinal, (a, b, length) in enumerate(
                    zip(points, points[1:], lengths, strict=False)
                ):
                    identifier = edge["id"] + ":sample:" + str(ordinal)
                    require(
                        len(identifier) <= 256 and identifier not in occupied,
                        "SAMPLED_EDGE_ID_COLLISION",
                    )
                    occupied.add(identifier)
                    start = cumulative / total
                    cumulative += length
                    end = 1.0 if ordinal == len(lengths) - 1 else cumulative / total
                    mapping.append((identifier, start, end))
                    lowered.append(
                        {
                            "id": identifier,
                            "kind": "line",
                            "controls": [],
                            "sampling_adapter": None,
                            "start": {"x": float(a[0]), "y": float(a[1])},
                            "end": {"x": float(b[0]), "y": float(b[1])},
                        }
                    )
                maps[key] = mapping
                sources.append(
                    {
                        "adapter": edge["sampling_adapter"],
                        "path": str(path),
                        "sha256": source["sha256"],
                        "semantic_edge": list(key),
                        "pieces": mapping,
                    }
                )
            contour["segments"] = lowered

    def piece(end, start, finish):
        mapping = maps[(end["panel_id"], end["shape_id"], end["edge_id"])]
        middle = (start + finish) / 2
        matches = [entry for entry in mapping if entry[1] <= middle <= entry[2]]
        require(len(matches) == 1, "SAMPLED_INTERVAL_MAPPING_AMBIGUOUS")
        identifier, low, high = matches[0]
        return {
            **end,
            "edge_id": identifier,
            "arc_start": float(max(0, (min(start, finish) - low) / (high - low))),
            "arc_end": float(min(1, (max(start, finish) - low) / (high - low))),
        }

    def breaks(end):
        a, b = end["arc_start"], end["arc_end"]
        cuts = {0.0, 1.0}
        for _, low, high in maps[(end["panel_id"], end["shape_id"], end["edge_id"])]:
            for point in (low, high):
                if a < point < b:
                    t = (point - a) / (b - a)
                    cuts.add(1 - t if end["reverse"] else t)
        return cuts

    def at_interval(end, t):
        return end["arc_start"] + (end["arc_end"] - end["arc_start"]) * (
            1 - t if end["reverse"] else t
        )

    seam_ids, seams = {}, []
    for seam in value["seams"]:
        cuts = sorted(breaks(seam["first"]) | breaks(seam["second"]))
        seam_ids[seam["id"]] = []
        for ordinal, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
            identifier = seam["id"] if len(cuts) == 2 else seam["id"] + ":sample:" + str(ordinal)
            seam_ids[seam["id"]].append(identifier)
            seams.append(
                {
                    **seam,
                    "id": identifier,
                    **{
                        side: piece(
                            seam[side], at_interval(seam[side], a), at_interval(seam[side], b)
                        )
                        for side in ("first", "second")
                    },
                }
            )
    value["seams"] = seams
    for panel in value["panels"]:
        for notch in panel["notches"]:
            mapping = maps[(panel["id"], "outline", notch["edge_id"])]
            ratio = notch["arc_ratio"]
            identifier, low, high = next(
                entry for entry in mapping if entry[1] <= ratio < entry[2] or ratio == entry[2] == 1
            )
            notch.update(edge_id=identifier, arc_ratio=float((ratio - low) / (high - low)))
    openings = []
    for opening in value["intended_openings"]:
        end, cuts = opening["endpoint"], sorted(breaks(opening["endpoint"]))
        for ordinal, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
            identifier = (
                opening["id"] if len(cuts) == 2 else opening["id"] + ":sample:" + str(ordinal)
            )
            openings.append(
                {"id": identifier, "endpoint": piece(end, at_interval(end, a), at_interval(end, b))}
            )
    value["intended_openings"] = openings
    value["folds"] = [
        (
            {
                **fold,
                "id": fold["id"] if len(targets) == 1 else fold["id"] + ":sample:" + str(i),
                "target_id": target,
            }
        )
        for fold in value["folds"]
        for targets in [
            seam_ids[fold["target_id"]] if fold["kind"] == "seam" else [fold["target_id"]]
        ]
        for i, target in enumerate(targets)
    ]
    resolved = GarmentSpecV1.model_validate(value)
    require(len({s.id for s in resolved.seams}) == len(resolved.seams), "SAMPLED_SEAM_ID_COLLISION")
    return resolved, {
        "original_spec_sha256": original_sha256,
        "resolved_spec_sha256": digest(resolved.model_dump(mode="json")),
        "source_assets": sources,
        "approval_scope": "freeze_this_resolved_spec_before_generated_batch_approval",
    }
