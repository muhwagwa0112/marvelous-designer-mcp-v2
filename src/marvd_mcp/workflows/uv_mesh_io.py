"""WP-9 workflow runner: Mesh topology, UV/UDIM packing & validation, PBR baking, and format I/O."""

from __future__ import annotations

import hashlib
import math
import struct
import zlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from ..artifacts.paths import InspectionLimits
from ..artifacts.zprj import inspect_zprj

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_VALID_BAKE_SIZES = frozenset({256, 512, 1024, 2048, 4096, 8192})
_VALID_BAKE_MAPS = frozenset(
    {"diffuse", "normal", "roughness", "metalness", "opacity", "displacement"}
)
_VALID_WELD_TYPES = frozenset(
    {"DEFAULT_WELDED", "FULLY_UNWELDED", "FULLY_WELDED", "SELECTED_WELDED"}
)


def udim_to_tile(udim: int) -> tuple[int, int]:
    """Convert Mari UDIM tile ID (1001..1999) into ``(u_tile, v_tile)``."""
    if type(udim) is not int or not 1001 <= udim <= 1999:
        raise ValueError(f"UDIM_TILE_INVALID:{udim}")
    offset = udim - 1001
    return offset % 10, offset // 10


def tile_to_udim(tile_x: int, tile_y: int) -> int:
    """Convert ``(u_tile, v_tile)`` into Mari UDIM tile ID (1001..1999)."""
    if (
        type(tile_x) is not int
        or type(tile_y) is not int
        or not (0 <= tile_x <= 9 and 0 <= tile_y <= 99)
    ):
        raise ValueError(f"UV_TILE_COORDS_INVALID:({tile_x},{tile_y})")
    return 1001 + tile_x + 10 * tile_y


def _resolve_obj_index(raw_index: int, total: int) -> int:
    if raw_index == 0:
        raise ValueError("OBJ_UV_INDEX_ZERO")
    resolved = raw_index - 1 if raw_index > 0 else total + raw_index
    if not 0 <= resolved < total:
        raise ValueError(f"OBJ_UV_INDEX_OUT_OF_RANGE:{raw_index}")
    return resolved


def _point_in_tile(u: float, v: float, tile_x: int, tile_y: int, margin: float) -> bool:
    return (
        tile_x - margin <= u <= tile_x + 1.0 + margin
        and tile_y - margin <= v <= tile_y + 1.0 + margin
    )


def _point_candidate_tiles(u: float, v: float, margin: float) -> set[tuple[int, int]]:
    """Return integer tile coordinates ``(tx, ty)`` containing ``(u, v)`` within ``margin``."""
    tx_candidates = {math.floor(u), math.floor(u - margin), math.floor(u + margin)}
    ty_candidates = {math.floor(v), math.floor(v - margin), math.floor(v + margin)}
    valid: set[tuple[int, int]] = set()
    for tx in tx_candidates:
        for ty in ty_candidates:
            if 0 <= tx <= 9 and 0 <= ty <= 99 and _point_in_tile(u, v, tx, ty, margin):
                valid.add((tx, ty))
    return valid


def validate_obj_uv_udim_bounds(
    obj_text: str,
    *,
    expected_tiles: dict[str, tuple[int, int]] | None = None,
    allowed_udims: set[int] | None = None,
    margin: float = 1e-4,
) -> dict[str, Any]:
    """Parse ``g``/``o``/``vt``/``f`` from exported OBJ and verify strict UDIM tile containment."""
    if not isinstance(obj_text, str) or not obj_text.strip():
        raise ValueError("OBJ_TEXT_EMPTY")
    if type(margin) not in (int, float) or not math.isfinite(margin) or margin < 0.0:
        raise ValueError("UV_MARGIN_INVALID")

    allowed_tile_coords: set[tuple[int, int]] | None = None
    if allowed_udims is not None:
        allowed_tile_coords = {udim_to_tile(u) for u in allowed_udims}
    elif expected_tiles is None:
        allowed_tile_coords = {(0, 0)}  # Default single-tile UDIM 1001.

    if expected_tiles is not None:
        for group_name, tile in expected_tiles.items():
            if (
                not isinstance(group_name, str)
                or not group_name
                or len(tile) != 2
                or not (0 <= tile[0] <= 9 and 0 <= tile[1] <= 99)
            ):
                raise ValueError(f"EXPECTED_TILE_INVALID:{group_name}:{tile}")

    vts: list[tuple[float, float]] = []
    current_group = "default"
    group_vt_indices: dict[str, set[int]] = {}
    group_faces: dict[str, list[list[int]]] = {}
    face_count = 0
    face_uv_refs = 0
    violations: list[dict[str, Any]] = []

    for line_no, raw_line in enumerate(obj_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        cmd = parts[0]
        if cmd in {"g", "o"}:
            name = " ".join(parts[1:]).strip()
            current_group = name or "default"
        elif cmd == "vt":
            if len(parts) < 3:
                violations.append(
                    {"reason": "VT_INCOMPLETE", "line": line_no, "group": current_group}
                )
                continue
            try:
                u, v = float(parts[1]), float(parts[2])
            except ValueError:
                violations.append(
                    {"reason": "VT_PARSE_ERROR", "line": line_no, "group": current_group}
                )
                continue
            if not (math.isfinite(u) and math.isfinite(v)):
                violations.append(
                    {"reason": "VT_NONFINITE", "line": line_no, "group": current_group}
                )
                vts.append((math.nan, math.nan))
                continue
            vts.append((u, v))
        elif cmd == "f":
            face_count += 1
            face_vts: list[int] = []
            for corner in parts[1:]:
                tokens = corner.split("/")
                if len(tokens) >= 2 and tokens[1]:
                    try:
                        vt_idx = _resolve_obj_index(int(tokens[1]), len(vts))
                    except ValueError as exc:
                        violations.append(
                            {
                                "reason": str(exc),
                                "line": line_no,
                                "group": current_group,
                            }
                        )
                        continue
                    face_vts.append(vt_idx)
                    face_uv_refs += 1
            if face_vts:
                group_vt_indices.setdefault(current_group, set()).update(face_vts)
                group_faces.setdefault(current_group, []).append(face_vts)

    if not vts:
        violations.append({"reason": "OBJ_NO_UV_COORDINATES", "group": None})
    if face_count > 0 and face_uv_refs == 0:
        violations.append({"reason": "OBJ_FACES_MISSING_UV_REFS", "group": None})

    # If there are vt entries but zero faces (pure UV point cloud), inspect under current_group.
    if vts and face_count == 0:
        group_vt_indices.setdefault(current_group, set()).update(range(len(vts)))

    groups_report: dict[str, dict[str, Any]] = {}
    all_observed_udims: set[int] = set()

    for group_name, vt_indices in sorted(group_vt_indices.items()):
        us: list[float] = []
        vs: list[float] = []
        group_udims: set[int] = set()
        expected_tile = expected_tiles.get(group_name) if expected_tiles is not None else None

        for idx in sorted(vt_indices):
            u, v = vts[idx]
            if not (math.isfinite(u) and math.isfinite(v)):
                violations.append(
                    {"reason": "UV_NONFINITE", "group": group_name, "vt_index": idx + 1}
                )
                continue
            us.append(u)
            vs.append(v)

            tx_raw, ty_raw = math.floor(u), math.floor(v)
            if 0 <= tx_raw <= 9 and 0 <= ty_raw <= 99:
                udim_val = tile_to_udim(tx_raw, ty_raw)
                group_udims.add(udim_val)
                all_observed_udims.add(udim_val)

            if expected_tile is not None:
                if not _point_in_tile(u, v, expected_tile[0], expected_tile[1], margin):
                    violations.append(
                        {
                            "reason": "UV_OUT_OF_EXPECTED_TILE",
                            "group": group_name,
                            "vt_index": idx + 1,
                            "u": u,
                            "v": v,
                            "expected_tile": list(expected_tile),
                            "expected_udim": tile_to_udim(*expected_tile),
                        }
                    )
            elif allowed_tile_coords is not None:
                candidates = _point_candidate_tiles(u, v, margin)
                if not (candidates & allowed_tile_coords):
                    violations.append(
                        {
                            "reason": "UV_OUT_OF_ALLOWED_UDIMS",
                            "group": group_name,
                            "vt_index": idx + 1,
                            "u": u,
                            "v": v,
                            "allowed_udims": sorted(tile_to_udim(*t) for t in allowed_tile_coords),
                        }
                    )

        # Check face-level cross-tile leakage when checking allowed_udims without per-group lock.
        if expected_tile is None and allowed_tile_coords is not None:
            for face_idx, f_vts in enumerate(group_faces.get(group_name, [])):
                common: set[tuple[int, int]] | None = None
                for idx in f_vts:
                    u, v = vts[idx]
                    if not (math.isfinite(u) and math.isfinite(v)):
                        common = set()
                        break
                    pts_tiles = _point_candidate_tiles(u, v, margin) & allowed_tile_coords
                    common = pts_tiles if common is None else (common & pts_tiles)
                if common is not None and not common:
                    violations.append(
                        {
                            "reason": "UV_FACE_CROSSES_UDIM_BOUNDARY",
                            "group": group_name,
                            "face_index": face_idx,
                        }
                    )

        groups_report[group_name] = {
            "uv_vertex_count": len(us),
            "uv_bounds": [min(us), min(vs), max(us), max(vs)] if us else None,
            "observed_udims": sorted(group_udims),
            "expected_tile": list(expected_tile) if expected_tile is not None else None,
            "expected_udim": tile_to_udim(*expected_tile) if expected_tile is not None else None,
        }

    if expected_tiles is not None:
        for expected_group, tile in expected_tiles.items():
            if expected_group not in groups_report:
                violations.append(
                    {
                        "reason": "EXPECTED_UV_GROUP_MISSING",
                        "group": expected_group,
                        "expected_tile": list(tile),
                        "expected_udim": tile_to_udim(*tile),
                    }
                )

    passed = len(violations) == 0 and len(vts) > 0 and (face_count == 0 or face_uv_refs > 0)
    return {
        "passed": passed,
        "uv_count": len(vts),
        "face_count": face_count,
        "face_uv_refs": face_uv_refs,
        "groups": groups_report,
        "observed_udims": sorted(all_observed_udims),
        "violations": violations,
    }


def verify_png_artifact(path: Path, *, min_width: int = 16, min_height: int = 16) -> dict[str, Any]:
    """Validate an emitted PNG texture using ``adapters.visual`` or stdlib IHDR/zlib."""
    path = Path(path)
    try:
        from ..adapters.visual import verify_image_artifact  # type: ignore[import-not-found]
    except ImportError:
        verify_image_artifact = None

    if callable(verify_image_artifact):
        info = dict(verify_image_artifact(path, min_width=min_width, min_height=min_height))
        info.setdefault("valid", True)
        return info

    if not path.is_file():
        raise ValueError(f"PNG_ARTIFACT_MISSING:{path}")
    data = path.read_bytes()
    if len(data) < 33 or not data.startswith(_PNG_SIGNATURE):
        raise ValueError(f"PNG_SIGNATURE_INVALID:{path}")

    # Parse chunks: verify IHDR first, collect IDAT payload, confirm IEND.
    pos = 8
    width = height = bit_depth = color_type = 0
    saw_ihdr = False
    saw_iend = False
    idat_chunks: list[bytes] = []
    while pos + 12 <= len(data):
        length, chunk_type = struct.unpack(">I4s", data[pos : pos + 8])
        chunk_start = pos + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            raise ValueError(f"PNG_CHUNK_TRUNCATED:{path}")
        payload = data[chunk_start:chunk_end]
        if chunk_type == b"IHDR":
            if length != 13:
                raise ValueError(f"PNG_IHDR_LENGTH_INVALID:{path}")
            width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
            saw_ihdr = True
        elif chunk_type == b"IDAT":
            idat_chunks.append(payload)
        elif chunk_type == b"IEND":
            saw_iend = True
            break
        pos = chunk_end + 4

    if not saw_ihdr or not saw_iend:
        raise ValueError(f"PNG_STRUCTURE_INCOMPLETE:{path}")
    if width < min_width or height < min_height:
        raise ValueError(f"PNG_DIMENSIONS_TOO_SMALL:{width}x{height}")
    if not idat_chunks:
        raise ValueError(f"PNG_IDAT_MISSING:{path}")
    try:
        raw_scanlines = zlib.decompress(b"".join(idat_chunks))
    except zlib.error as exc:
        raise ValueError(f"PNG_IDAT_CORRUPT:{path}") from exc
    if not raw_scanlines:
        raise ValueError(f"PNG_DECODED_EMPTY:{path}")

    return {
        "valid": True,
        "format": "png",
        "path": str(path),
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _parse_mesh_counts(raw: Mapping[str, Any]) -> tuple[int, int]:
    """Extract ``(triangle_count, quad_count)`` from ``GetMeshCountByType`` dict."""
    tri_count = 0
    quad_count = 0
    # MD 2026.1.263 live GetMeshCountByType(pattern_index) returns:
    # {'Mesh Type': 'Triangle'|'Quad', 'Face Count': '<int>', 'Vertex Count': '<int>'}.
    mesh_type_raw = raw.get("Mesh Type") or raw.get("mesh_type")
    face_count_raw = raw.get("Face Count") or raw.get("face_count")
    if isinstance(mesh_type_raw, str):
        try:
            faces = int(float(str(face_count_raw).strip())) if face_count_raw is not None else 0
        except (TypeError, ValueError):
            faces = 0
        low_mt = mesh_type_raw.strip().lower()
        if "quad" in low_mt:
            quad_count += max(faces, 1 if face_count_raw is None else faces)
        elif "tri" in low_mt:
            tri_count += max(faces, 1 if face_count_raw is None else faces)
        if tri_count > 0 or quad_count > 0:
            return tri_count, quad_count
    for key, val in raw.items():
        low = str(key).strip().lower()
        try:
            num = int(float(str(val).strip()))
        except (TypeError, ValueError):
            continue
        if "quad" in low:
            quad_count += num
        elif "tri" in low:
            tri_count += num
    return tri_count, quad_count


def _build_export_option(
    *,
    thin: bool = False,
    weld: str = "DEFAULT_WELDED",
    scale: float = 0.001,
    include_textures: bool = True,
    unified_texture: bool = False,
    texture_size: int = 2048,
    texture_margin: float = 0.01,
    fill_seam: int = 10,
    maps: Sequence[str] = (),
) -> dict[str, Any]:
    if weld not in _VALID_WELD_TYPES:
        raise ValueError(f"WELD_TYPE_INVALID:{weld}")
    map_set = {m.lower() for m in maps}
    fields: dict[str, Any] = {
        "axisX": 0,
        "axisY": 1,
        "axisZ": 2,
        "bCreateMetallicRoughnessMap": False,
        "bCreateUnifiedTexture": bool(unified_texture),
        "bDiffuseColorCombined": False,
        "bEmbedded": False,
        "bExcludeAmbient": False,
        "bExportAvatar": False,
        "bExportFabric": bool(include_textures),
        "bExportGarment": True,
        "bExportLight": False,
        "bIncludeHiddenObject": False,
        "bIncludeInnerShape": False,
        "bInvertX": False,
        "bInvertY": False,
        "bInvertZ": False,
        "bMetaData": False,
        "bOpacityMap": "opacity" in map_set,
        "bSaveColorWays": False,
        "bSaveColorWaysSingleFile": False,
        "bSaveInZip": False,
        "bSingleObject": False,
        "bThin": bool(thin),
        "bTrace2DPatternsUVMap": False,
        "bUnifiedDiffuseMap": "diffuse" in map_set,
        "bUnifiedDisplacementMap": "displacement" in map_set,
        "bUnifiedMetalnessMap": "metalness" in map_set,
        "bUnifiedNormalMap": "normal" in map_set,
        "bUnifiedOpacityMap": "opacity" in map_set,
        "bUnifiedRoughnessMap": "roughness" in map_set,
        "bUnifiedUVCoordinates": bool(unified_texture),
        "bUseInifinteSeams": False,
        "scale": float(scale),
        "unifiedTextureBakeMargin": float(texture_margin),
        "unifiedTextureBakeRelateive": True,
        "unifiedTextureFillSeamSize": int(fill_seam),
        "unifiedTextureSize": float(texture_size),
        "weldType": {"$codec": "enum", "type": "WELD_TYPE", "name": weld},
    }
    return {"$codec": "native", "type": "ImportExportOption", "fields": fields}


def _build_usd_option(*, meters_per_unit: float = 0.001, up_axis: int = 1) -> dict[str, Any]:
    return {
        "$codec": "native",
        "type": "ExportUSDOption",
        "fields": {
            "m_avatarPrimPath": "/Avatar",
            "m_bAssignAvatar": False,
            "m_bAssignGarment": True,
            "m_bAssignSceneNProp": False,
            "m_bExportSimulationData": False,
            "m_bExportStrandData": False,
            "m_garmentPrimPath": "/Garment",
            "m_metersPerUnit": float(meters_per_unit),
            "m_sceneNPropPrimPath": "/Scene",
            "m_upAxis": int(up_axis),
        },
    }


def _file_summary(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"path": str(path), "exists": False, "bytes": 0, "sha256": None}
    data = path.read_bytes()
    return {
        "path": str(path),
        "exists": True,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


class UvMeshAndIoRunner:
    """Orchestrates MD 2026.1.263 mesh topology, UV/UDIM packing, PBR baking, and format I/O."""

    def __init__(
        self,
        session: Any,
        *,
        usd_normalizer: Callable[[Path], dict[str, Any]] | None = None,
        consumers: Mapping[str, Callable[[Path], dict[str, Any]]] | None = None,
    ) -> None:
        self.session = session
        self.usd_normalizer = usd_normalizer
        self.consumers = dict(consumers or {})

    def _call(self, module: str, function: str, args: list[Any]) -> Any:
        op = {
            "kind": "api",
            "capability_id": f"api.{module}.{function}",
            "module": module,
            "function": function,
            "workflow": None,
            "args": args,
            "kwargs": {},
        }
        response = self.session.call(op)
        from ..shared.v4_unwrap import V4ReceiptError, unwrap_session_result

        try:
            return unwrap_session_result(response, capability_id=op["capability_id"])
        except V4ReceiptError as exc:
            raise ValueError(exc.reason_code) from exc

    def set_mesh_topology(
        self,
        pattern_indices: Sequence[int],
        mesh_type: Literal["Triangle", "Quad"] = "Quad",
    ) -> dict[str, Any]:
        """Set pattern mesh type (``Quad``/``Triangle``) and verify via ``GetMeshCountByType``."""
        if mesh_type not in {"Triangle", "Quad"}:
            raise ValueError(f"MESH_TYPE_INVALID:{mesh_type}")
        indices = [int(i) for i in pattern_indices]
        if not indices or any(i < 0 for i in indices):
            raise ValueError("PATTERN_INDICES_INVALID")

        per_pattern: dict[int, dict[str, Any]] = {}
        for idx in indices:
            self._call("pattern_api", "SetMeshTypeW", [idx, mesh_type])
            counts = self._call("pattern_api", "GetMeshCountByType", [idx])
            if not isinstance(counts, Mapping):
                raise ValueError(f"MESH_COUNT_READBACK_INVALID:pattern={idx}")
            tri_count, quad_count = _parse_mesh_counts(counts)
            if mesh_type == "Quad" and quad_count <= 0:
                raise ValueError(
                    f"MESH_TOPOLOGY_READBACK_MISMATCH:pattern={idx}:expected=Quad:tri={tri_count}:quad={quad_count}"
                )
            if mesh_type == "Triangle" and (tri_count <= 0 or quad_count > 0):
                raise ValueError(
                    f"MESH_TOPOLOGY_READBACK_MISMATCH:pattern={idx}:expected=Triangle:tri={tri_count}:quad={quad_count}"
                )
            per_pattern[idx] = {
                "triangle_count": tri_count,
                "quad_count": quad_count,
                "raw": dict(counts),
            }

        return {
            "status": "ok",
            "mesh_type": mesh_type,
            "verified": True,
            "patterns": per_pattern,
        }

    def _move_patterns_to_uv_space(
        self,
        group: list[int],
        tile_x: int,
        tile_y: int,
        *,
        allow_rotation: bool,
        padding: float,
    ) -> Any:
        """Move patterns to a UDIM tile, bootstrapping UV dummies via UVPacking if needed."""
        import json as _json

        def _invoke_move() -> Any:
            return self._call(
                "pattern_api",
                "MovePatternsToUVSpace",
                [group, tile_x, tile_y, 0.0, 0.0, allow_rotation, 1.0, float(padding)],
            )

        def _parse_error(raw: Any) -> str | None:
            if isinstance(raw, str) and raw.strip().startswith("{"):
                try:
                    parsed = _json.loads(raw)
                except ValueError:
                    return None
                if isinstance(parsed, Mapping):
                    status = str(parsed.get("status", "")).strip().lower()
                    if status in {"error", "failed", "failure"} or parsed.get("success") is False:
                        return str(parsed.get("message") or parsed.get("error") or status)
            return None

        ret = _invoke_move()
        err = _parse_error(ret)
        if err and "no uv dummies" in err.lower():
            # Observed live on MD 2026.1.263: newly created patterns have no UV dummies
            # until UVPacking initializes UV space.
            self._call(
                "utility_api",
                "UVPacking",
                [True, True, False, float(padding), 3, [0]],
            )
            ret = _invoke_move()
            err = _parse_error(ret)
        if err:
            raise ValueError(f"MOVE_PATTERNS_TO_UV_SPACE_FAILED:{err}")
        return ret

    def pack_uvs_and_udim(
        self,
        *,
        mode: Literal["single_tile", "udim_by_fabric", "udim_explicit"] = "single_tile",
        pattern_indices: Sequence[int] | None = None,
        padding: float = 0.01,
        fix_scale_ratio: bool = True,
        advanced_search: bool = True,
        fidelity: int = 3,
        rotation_angle_options: Sequence[int] = (0, 90, 180, 270),
        fill_ratio: float = 0.98,
        udim_map: Mapping[int, int] | None = None,
        fabric_by_pattern: Mapping[int, int] | None = None,
        non_fabric_udim: int | None = None,
        non_fabric_components: Sequence[str] = (),
        obj_text: str | None = None,
        expected_tiles: dict[str, tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        """Pack UVs into single tile or UDIMs, read back UV space, and validate OBJ UVs."""
        if mode not in {"single_tile", "udim_by_fabric", "udim_explicit"}:
            raise ValueError(f"UV_PACK_MODE_INVALID:{mode}")

        if pattern_indices is None:
            count = self._call("pattern_api", "GetPatternCount", [])
            indices = list(range(int(count)))
        else:
            indices = [int(i) for i in pattern_indices]
        if not indices:
            raise ValueError("UV_PACK_NO_PATTERNS")

        assigned_udims: dict[int, int] = {}
        if mode == "single_tile":
            ok = self._call(
                "utility_api",
                "UVPacking",
                [
                    True,
                    bool(fix_scale_ratio),
                    bool(advanced_search),
                    float(padding),
                    int(fidelity),
                    [int(a) for a in rotation_angle_options],
                ],
            )
            if ok is False:
                raise ValueError("UV_PACKING_RETURNED_FALSE")
            for idx in indices:
                assigned_udims[idx] = 1001
        elif mode == "udim_by_fabric":
            fabric_groups: dict[int, list[int]] = {}
            for idx in indices:
                if fabric_by_pattern is not None and idx in fabric_by_pattern:
                    fab_idx = int(fabric_by_pattern[idx])
                else:
                    fab_idx = int(self._call("fabric_api", "GetFabricIndexForPattern", [idx]))
                fabric_groups.setdefault(fab_idx, []).append(idx)
            for tile_offset, fab_idx in enumerate(sorted(fabric_groups)):
                udim = 1001 + tile_offset
                tile_x, tile_y = udim_to_tile(udim)
                group = fabric_groups[fab_idx]
                self._move_patterns_to_uv_space(
                    group,
                    tile_x,
                    tile_y,
                    allow_rotation=bool(rotation_angle_options),
                    padding=float(padding),
                )
                for idx in group:
                    assigned_udims[idx] = udim
        else:  # udim_explicit
            if not udim_map:
                raise ValueError("UDIM_EXPLICIT_MAP_REQUIRED")
            by_udim: dict[int, list[int]] = {}
            for idx in indices:
                if idx not in udim_map:
                    raise ValueError(f"UDIM_EXPLICIT_MISSING_PATTERN:{idx}")
                udim = int(udim_map[idx])
                udim_to_tile(udim)  # Validate 1001..1999 range.
                by_udim.setdefault(udim, []).append(idx)
                assigned_udims[idx] = udim
            for udim, group in sorted(by_udim.items()):
                tile_x, tile_y = udim_to_tile(udim)
                if len(group) == 1:
                    fit_ok = self._call(
                        "pattern_api",
                        "FitPatternUVToUDIM",
                        [group[0], udim, float(fill_ratio)],
                    )
                    if fit_ok is False:
                        raise ValueError(f"FIT_PATTERN_UV_TO_UDIM_FAILED:{group[0]}:{udim}")
                else:
                    self._move_patterns_to_uv_space(
                        group,
                        tile_x,
                        tile_y,
                        allow_rotation=bool(rotation_angle_options),
                        padding=float(padding),
                    )

        if non_fabric_udim is not None:
            nf_tx, nf_ty = udim_to_tile(int(non_fabric_udim))
            self._call(
                "pattern_api",
                "MoveNonFabricObjectsToUVSpace",
                [
                    indices,
                    nf_tx,
                    nf_ty,
                    0.0,
                    0.0,
                    False,
                    1.0,
                    float(padding),
                    list(non_fabric_components),
                ],
            )

        readback: dict[int, Any] = {}
        for idx in indices:
            readback[idx] = self._call("pattern_api", "GetPatternUVSpace", [idx])

        obj_validation: dict[str, Any] | None = None
        if obj_text is not None:
            target_udims = set(assigned_udims.values())
            if non_fabric_udim is not None:
                target_udims.add(int(non_fabric_udim))
            obj_validation = validate_obj_uv_udim_bounds(
                obj_text,
                expected_tiles=expected_tiles,
                allowed_udims=None if expected_tiles is not None else target_udims,
            )
            if not obj_validation["passed"]:
                raise ValueError(f"UV_UDIM_BOUNDS_VIOLATION:{len(obj_validation['violations'])}")

        return {
            "status": "ok",
            "mode": mode,
            "assigned_udims": assigned_udims,
            "pattern_uv_spaces": readback,
            "obj_uv_validation": obj_validation,
        }

    def bake_pbr_textures(
        self,
        output_dir: str | Path,
        *,
        size: int = 2048,
        margin: float = 0.01,
        fill_seam: int = 10,
        maps: Sequence[str] = (
            "diffuse",
            "normal",
            "roughness",
            "metalness",
            "opacity",
            "displacement",
        ),
        save_in_zip: bool = False,
        prefix: str = "garment_bake",
        min_width: int = 16,
        min_height: int = 16,
    ) -> dict[str, Any]:
        """Bake unified PBR UV texture maps via ``BakeUVTextureW`` and verify every emitted PNG."""
        if int(size) not in _VALID_BAKE_SIZES:
            raise ValueError(f"BAKE_TEXTURE_SIZE_INVALID:{size}")
        if margin < 0.0 or fill_seam < 0:
            raise ValueError("BAKE_MARGIN_OR_FILL_SEAM_INVALID")
        normalized_maps = [str(m).strip().lower() for m in maps]
        if not normalized_maps or any(m not in _VALID_BAKE_MAPS for m in normalized_maps):
            raise ValueError(f"BAKE_MAPS_INVALID:{maps}")

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target_path = out_dir / f"{prefix}.png"

        option_payload = _build_export_option(
            thin=True,
            include_textures=True,
            unified_texture=True,
            texture_size=int(size),
            texture_margin=float(margin),
            fill_seam=int(fill_seam),
            maps=normalized_maps,
        )
        returned_paths = self._call(
            "utility_api", "BakeUVTextureW", [str(target_path), option_payload, bool(save_in_zip)]
        )
        if not isinstance(returned_paths, (list, tuple)) or not returned_paths:
            raise ValueError("BAKE_UV_TEXTURE_RETURNED_EMPTY")

        verified_files: list[dict[str, Any]] = []
        for raw_path in returned_paths:
            file_path = Path(str(raw_path))
            verified = verify_png_artifact(file_path, min_width=min_width, min_height=min_height)
            verified_files.append(verified)

        return {
            "status": "ok",
            "output_dir": str(out_dir),
            "size": int(size),
            "margin": float(margin),
            "fill_seam": int(fill_seam),
            "maps_requested": normalized_maps,
            "files": verified_files,
        }

    def export_production_bundle(
        self,
        output_dir: str | Path,
        *,
        formats: Sequence[str] = ("zprj", "zpac", "obj", "fbx", "usd"),
        stem: str = "garment",
        thin: bool = False,
        weld: str = "DEFAULT_WELDED",
        scale: float = 0.001,
        include_textures: bool = True,
        normalize_usd: bool = True,
        validate_zprj: bool = True,
        run_consumers: bool = False,
    ) -> dict[str, Any]:
        """Export full multi-format production bundle with ZPRJ validation and USD normals."""
        if not formats:
            raise ValueError("EXPORT_FORMATS_EMPTY")
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        ie_option = _build_export_option(
            thin=thin, weld=weld, scale=scale, include_textures=include_textures
        )
        usd_option = _build_usd_option(meters_per_unit=0.001 if scale == 1.0 else scale)

        exports: dict[str, dict[str, Any]] = {}
        zprj_validation: dict[str, Any] | None = None
        usd_normalization: dict[str, Any] | None = None
        consumer_results: dict[str, Any] = {}
        failures: list[str] = []

        for raw_fmt in formats:
            fmt = str(raw_fmt).strip().lower()
            if fmt == "zprj":
                target = out_dir / f"{stem}.zprj"
                ret = self._call("export_api", "ExportZPrjW", [str(target), False])
                primary = Path(str(ret))
                summary = _file_summary(primary)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:zprj:{primary}")
                if validate_zprj:
                    clo_valid = self._call("utility_api", "ValidateCLOFileW", [str(primary)])
                    if isinstance(clo_valid, Mapping):
                        status_val = (
                            str(clo_valid.get("status", clo_valid.get("valid", "ok")))
                            .strip()
                            .lower()
                        )
                        if status_val in {"false", "error", "failed", "invalid"}:
                            failures.append(f"zprj_clo_validation_failed:{status_val}")
                    archive_check: dict[str, Any] | None = None
                    if primary.is_file():
                        insp = inspect_zprj(primary, InspectionLimits())
                        archive_check = {
                            "status": insp.structure,
                            "reference_state": insp.reference_state,
                            "details": insp.details,
                        }
                        if insp.structure != "passed":
                            failures.append(f"zprj_archive_inspection_failed:{insp.structure}")
                    else:
                        failures.append("zprj_archive_missing_for_inspection")
                    zprj_validation = {
                        "clo_validation": dict(clo_valid)
                        if isinstance(clo_valid, Mapping)
                        else {"raw": clo_valid},
                        "archive_inspection": archive_check,
                    }
                exports["zprj"] = {"primary": summary, "returned": [str(primary)]}
            elif fmt == "zpac":
                target = out_dir / f"{stem}.zpac"
                ret = self._call("export_api", "ExportZPacW", [str(target)])
                primary = Path(str(ret))
                summary = _file_summary(primary)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:zpac:{primary}")
                exports["zpac"] = {"primary": summary, "returned": [str(primary)]}
            elif fmt == "obj":
                target = out_dir / f"{stem}.obj"
                ret = self._call("export_api", "ExportOBJW", [str(target), ie_option])
                paths = [str(p) for p in (ret if isinstance(ret, (list, tuple)) else [ret])]
                summary = _file_summary(Path(paths[0])) if paths else _file_summary(target)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:obj:{summary['path']}")
                exports["obj"] = {"primary": summary, "returned": paths}
            elif fmt == "fbx":
                target = out_dir / f"{stem}.fbx"
                ret = self._call("export_api", "ExportFBXW", [str(target), ie_option])
                paths = [str(p) for p in (ret if isinstance(ret, (list, tuple)) else [ret])]
                summary = _file_summary(Path(paths[0])) if paths else _file_summary(target)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:fbx:{summary['path']}")
                exports["fbx"] = {"primary": summary, "returned": paths}
            elif fmt == "usd":
                target = out_dir / f"{stem}.usd"
                ret = self._call("export_api", "ExportUSDW", [str(target), ie_option, usd_option])
                paths = [str(p) for p in (ret if isinstance(ret, (list, tuple)) else [ret])]
                primary = Path(paths[0]) if paths else target
                summary = _file_summary(primary)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:usd:{primary}")
                elif normalize_usd:
                    normalizer = self.usd_normalizer
                    if normalizer is None:
                        try:
                            from ..artifacts.usd_normalization import normalize_usd_normals

                            normalizer = normalize_usd_normals
                        except ImportError:
                            normalizer = None
                    if callable(normalizer):
                        try:
                            usd_normalization = dict(normalizer(primary))
                            if usd_normalization.get("status") in {"failed", "error"}:
                                reason = usd_normalization.get("reason") or usd_normalization.get(
                                    "status"
                                )
                                failures.append(f"usd_normalization_failed:{reason}")
                        except Exception as exc:
                            usd_normalization = {
                                "status": "failed",
                                "reason": str(exc)[:200],
                            }
                            failures.append(f"usd_normalization_error:{str(exc)[:120]}")
                    else:
                        usd_normalization = {
                            "status": "failed",
                            "reason": "USD_NORMALIZER_UNAVAILABLE",
                        }
                        failures.append("usd_normalizer_unavailable")
                exports["usd"] = {"primary": _file_summary(primary), "returned": paths}
            elif fmt in {"alembic", "abc"}:
                target = out_dir / f"{stem}.abc"
                ret = self._call("export_api", "ExportAlembicW", [str(target), ie_option])
                paths = [str(p) for p in (ret if isinstance(ret, (list, tuple)) else [ret])]
                summary = _file_summary(Path(paths[0])) if paths else _file_summary(target)
                if not summary["exists"] or summary["bytes"] <= 0:
                    failures.append(f"export_missing_or_empty:alembic:{summary['path']}")
                exports["alembic"] = {"primary": summary, "returned": paths}
            else:
                raise ValueError(f"UNSUPPORTED_EXPORT_FORMAT:{fmt}")

            if run_consumers and fmt in self.consumers:
                primary_path = Path(exports[fmt if fmt != "abc" else "alembic"]["primary"]["path"])
                try:
                    c_res = dict(self.consumers[fmt](primary_path))
                    consumer_results[fmt] = c_res
                    if c_res.get("status") in {"failed", "error"} or c_res.get("passed") is False:
                        failures.append(f"consumer_failed:{fmt}")
                except Exception as exc:
                    consumer_results[fmt] = {"status": "failed", "error": str(exc)[:200]}
                    failures.append(f"consumer_error:{fmt}:{str(exc)[:120]}")

        return {
            "status": "ok" if not failures else "failed",
            "output_dir": str(out_dir),
            "formats": list(exports.keys()),
            "exports": exports,
            "zprj_validation": zprj_validation,
            "usd_normalization": usd_normalization,
            "consumers": consumer_results,
            "failures": failures,
        }

    def import_alembic(
        self,
        alembic_path: str | Path,
        *,
        option_fields: Mapping[str, Any] | None = None,
        require_exists: bool = True,
    ) -> dict[str, Any]:
        """Import an Alembic (``.abc``) archive with explicit ``ImportAlembicOption`` and readback.

        By default sends empty ``fields: {}`` so MD applies its native defaults without guessing
        unprobed enum/scale fields; explicit field overrides are strictly validated against
        ``IMPORT_ALEMBIC_OPTION_FIELDS`` (preserving verbatim ``boolAlignBottonToGround``).
        """
        from ..modal_hazards import modal_hazard
        from ..uv_mesh_bindings import IMPORT_ALEMBIC_OPTION_FIELDS

        path_str = str(alembic_path).strip() if alembic_path is not None else ""
        if not path_str or "\x00" in path_str:
            raise ValueError("ALEMBIC_PATH_INVALID")
        path_obj = Path(path_str)
        if path_obj.suffix.lower() != ".abc":
            raise ValueError(f"ALEMBIC_EXTENSION_INVALID:{path_obj.suffix}")
        if require_exists and not path_obj.is_file():
            raise ValueError(f"ALEMBIC_FILE_MISSING:{path_obj}")

        fields_payload: dict[str, Any] = {}
        if option_fields is not None:
            if not isinstance(option_fields, Mapping):
                raise ValueError("ALEMBIC_OPTION_FIELDS_MAPPING_REQUIRED")
            for key, val in option_fields.items():
                expected_type = IMPORT_ALEMBIC_OPTION_FIELDS.get(key)
                if expected_type is None:
                    raise ValueError(f"ALEMBIC_OPTION_FIELD_UNKNOWN:{key}")
                if expected_type == "bool":
                    if type(val) is not bool:
                        raise ValueError(f"ALEMBIC_OPTION_FIELD_TYPE_INVALID:{key}:bool")
                    fields_payload[key] = val
                elif expected_type == "int":
                    if type(val) is not int:
                        raise ValueError(f"ALEMBIC_OPTION_FIELD_TYPE_INVALID:{key}:int")
                    fields_payload[key] = val
                elif expected_type == "float":
                    if type(val) not in (int, float) or not math.isfinite(float(val)):
                        raise ValueError(f"ALEMBIC_OPTION_FIELD_TYPE_INVALID:{key}:float")
                    fields_payload[key] = float(val)

        envelope = {
            "$codec": "native",
            "type": "ImportAlembicOption",
            "fields": fields_payload,
        }
        hazard = modal_hazard("import_api", "ImportAlembic", [str(path_obj), envelope], {})
        if hazard is not None:
            raise ValueError(hazard)

        before_patterns = self._call("pattern_api", "GetPatternCount", [])
        before_avatars = self._call("export_api", "GetAvatarCount", [])
        imported = self._call("import_api", "ImportAlembic", [str(path_obj), envelope])
        after_patterns = self._call("pattern_api", "GetPatternCount", [])
        after_avatars = self._call("export_api", "GetAvatarCount", [])

        return {
            "status": "ok" if imported is True else "failed",
            "reason_code": None if imported is True else "ALEMBIC_IMPORT_RETURNED_FALSE",
            "path": str(path_obj),
            "imported": imported is True,
            "option_envelope": envelope,
            "scene_delta": {
                "patterns_before": before_patterns,
                "patterns_after": after_patterns,
                "avatars_before": before_avatars,
                "avatars_after": after_avatars,
            },
        }
