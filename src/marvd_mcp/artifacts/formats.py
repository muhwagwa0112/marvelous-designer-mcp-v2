"""OBJ/MTL parsing and optional real OpenUSD layer parsing. No exporters."""

from __future__ import annotations

import importlib
import math
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ..presets.export_profiles import ExportError
from .paths import InspectionLimits, file_record, text_lines


@dataclass(frozen=True)
class FormatInspection:
    structure: str
    references: tuple[str, ...] = ()
    reference_state: str = "passed"
    details: dict = field(default_factory=dict)
    reason_code: str | None = None
    reference_scope: str = "filesystem"


def _tokens(line: str) -> list[str]:
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""  # Do not silently erase Windows path separators.
    lexer.commenters = "#"
    try:
        return list(lexer)
    except ValueError as exc:
        raise ExportError("ARTIFACT_QUOTING_INVALID") from exc


def _numbers(values: list[str]) -> list[float]:
    try:
        numbers = [float(value) for value in values]
    except ValueError as exc:
        raise ExportError("MESH_NUMBER_INVALID") from exc
    if any(not math.isfinite(value) for value in numbers):
        raise ExportError("MESH_NUMBER_NONFINITE")
    return numbers


def inspect_obj(
    path: Path,
    limits: InspectionLimits,
    *,
    retain_geometry: bool = False,
    max_vertices: int = 250_000,
    max_faces: int = 500_000,
    max_face_corners: int = 2_000_000,
    max_texcoords: int = 500_000,
    max_normals: int = 500_000,
) -> FormatInspection:
    """One validator for syntax and optional complete raw corner/scope acquisition.

    Retained v records require XYZ, matching the geometry reader's prior contract.
    vt arity (1/2/3) is preserved, never interpreted as material coordinates.
    """
    if type(retain_geometry) is not bool:
        raise ExportError("OBJ_RETENTION_OPTION_INVALID")
    if retain_geometry and any(
        type(n) is not int or n <= 0
        for n in (max_vertices, max_faces, max_face_corners, max_texcoords, max_normals)
    ):
        raise ExportError("MESH_OBSERVATION_LIMIT_INVALID")
    raw = {
        "vertices": [],
        "texture_coordinates": [],
        "normals": [],
        "faces": [],
        "face_corners": [],
        "face_scopes": [],
        "scope_records": [],
    }
    active_object, active_groups = None, []
    corner_count = scope_items = scope_bytes = 0
    active_scope_bytes = 0
    counts = {"v": 0, "vt": 0, "vn": 0, "faces": 0}
    bounds = [[math.inf] * 3, [-math.inf] * 3]
    references, materials = [], set()
    active_material = None
    missing_uv = missing_material = False
    for line in text_lines(path, limits):
        parts = _tokens(line)
        if not parts:
            continue
        command, values = parts[0], parts[1:]
        if command in {"v", "vt", "vn"}:
            permitted = {"v": {3, 4, 6}, "vt": {1, 2, 3}, "vn": {3}}[command]
            if len(values) not in permitted:
                raise ExportError("OBJ_VERTEX_ARITY_INVALID")
            numbers = _numbers(values)
            if retain_geometry:
                cap = {"v": max_vertices, "vt": max_texcoords, "vn": max_normals}[command]
                if counts[command] >= cap:
                    raise ExportError(
                        "MESH_OBSERVATION_"
                        + {"v": "VERTEX", "vt": "UV", "vn": "NORMAL"}[command]
                        + "_LIMIT"
                    )
                if command == "v" and len(numbers) != 3:
                    raise ExportError("OBJ_VERTEX_SEMANTICS_UNSUPPORTED")
                raw[
                    {"v": "vertices", "vt": "texture_coordinates", "vn": "normals"}[command]
                ].append(numbers)
            counts[command] += 1
            if command == "v":
                for axis in range(3):
                    bounds[0][axis] = min(bounds[0][axis], numbers[axis])
                    bounds[1][axis] = max(bounds[1][axis], numbers[axis])
        elif command == "f":
            if len(values) < 3:
                raise ExportError("OBJ_FACE_ARITY_INVALID")
            if retain_geometry:
                corner_count += len(values)
                if counts["faces"] >= max_faces or corner_count > max_face_corners:
                    raise ExportError("MESH_OBSERVATION_FACE_OR_CORNER_LIMIT")
            vertices, corners = [], []
            for corner in values:
                resolved_corner = [None, None, None]
                indices = corner.split("/")
                if len(indices) > 3 or not indices[0]:
                    raise ExportError("OBJ_FACE_INDEX_INVALID")
                if len(indices) < 2 or not indices[1]:
                    missing_uv = True
                for position, index_text in enumerate(indices):
                    if not index_text:
                        if position != 1 or len(indices) != 3 or not indices[2]:
                            raise ExportError("OBJ_FACE_INDEX_INVALID")
                        continue
                    if not re.fullmatch(r"-?[0-9]+", index_text):
                        raise ExportError("OBJ_FACE_INDEX_INVALID")
                    index = int(index_text)
                    available = counts[("v", "vt", "vn")[position]]
                    resolved = index - 1 if index > 0 else available + index
                    if index == 0 or not 0 <= resolved < available:
                        raise ExportError("OBJ_FACE_INDEX_OUT_OF_RANGE")
                    resolved_corner[position] = resolved
                    if position == 0:
                        vertices.append(resolved)
                if retain_geometry:
                    corners.append(resolved_corner)
            if len(set(vertices)) < 3:
                raise ExportError("OBJ_FACE_DEGENERATE_INDICES")
            if retain_geometry:
                scope_items += len(active_groups) + 2
                scope_bytes += active_scope_bytes
                if scope_items > max_face_corners or scope_bytes > min(
                    limits.max_text_bytes, limits.max_total_bytes
                ):
                    raise ExportError("MESH_OBSERVATION_SCOPE_LIMIT")
                raw["faces"].append(vertices)
                raw["face_corners"].append(corners)
                raw["face_scopes"].append(
                    {
                        "object": active_object,
                        "groups": list(active_groups),
                        "material": active_material,
                    }
                )
            counts["faces"] += 1
            if active_material is None:
                missing_material = True
        elif command == "mtllib":
            if not values:
                raise ExportError("OBJ_MATERIAL_REFERENCE_EMPTY")
            references.extend(values)
        elif command == "usemtl":
            if not values:
                raise ExportError("OBJ_MATERIAL_NAME_EMPTY")
            active_material = " ".join(values)
            materials.add(active_material)
        elif command in {"o", "g", "s"}:
            if command == "o":
                active_object = " ".join(values) if values else None
            if command == "g":
                active_groups = list(values)
        else:
            raise ExportError("OBJ_RECORD_UNSUPPORTED", command)
        if retain_geometry and command in {"o", "g", "usemtl"}:
            active_scope_bytes = sum(
                len(name.encode("utf-8"))
                for name in [active_object or "", active_material or "", *active_groups]
            )
        if retain_geometry and command in {"o", "g", "s", "usemtl", "mtllib"}:
            raw["scope_records"].append(
                {"record": command, "values": list(values), "face_offset": counts["faces"]}
            )
    if counts["v"] < 3 or counts["faces"] == 0:
        raise ExportError("OBJ_MESH_EMPTY")
    return FormatInspection(
        "passed",
        tuple(references),
        details={
            **counts,
            "bounds": bounds,
            "used_materials": sorted(materials),
            "all_faces_have_uv": not missing_uv,
            "all_faces_have_material": not missing_material,
            "scope": "polygon_syntax_indices_finite_coordinates_not_topology_quality",
            **({"raw_geometry": raw} if retain_geometry else {}),
        },
    )


_MAP_KEYS = {
    "map_ka",
    "map_kd",
    "map_ks",
    "map_ke",
    "map_ns",
    "map_d",
    "map_bump",
    "bump",
    "disp",
    "decal",
    "refl",
    "norm",
    "map_pr",
    "map_pm",
    "map_ps",
}
_FIXED_OPTIONS = {
    "-blendu": 1,
    "-blendv": 1,
    "-boost": 1,
    "-mm": 2,
    "-texres": 1,
    "-clamp": 1,
    "-bm": 1,
    "-imfchan": 1,
    "-type": 1,
    "-cc": 1,
}


def _texture_path(values: list[str]) -> str:
    index = 0
    while index < len(values) and values[index].startswith("-"):
        option = values[index].lower()
        index += 1
        if option in {"-o", "-s", "-t"}:
            count = 0
            while index < len(values) and count < 3:
                try:
                    number = float(values[index])
                except ValueError:
                    break
                if not math.isfinite(number):
                    raise ExportError("MTL_OPTION_NONFINITE")
                index += 1
                count += 1
            if not count:
                raise ExportError("MTL_OPTION_ARGUMENT_MISSING")
        elif option in _FIXED_OPTIONS:
            index += _FIXED_OPTIONS[option]
        else:
            raise ExportError("MTL_OPTION_UNSUPPORTED", option)
    if index >= len(values):
        raise ExportError("MTL_TEXTURE_PATH_MISSING")
    return " ".join(values[index:])


def inspect_mtl(path: Path, limits: InspectionLimits) -> FormatInspection:
    materials, refs = set(), []
    values_by_material = {}
    current = None
    for line in text_lines(path, limits):
        parts = _tokens(line)
        if not parts:
            continue
        command, values = parts[0].lower(), parts[1:]
        if command == "newmtl":
            current = " ".join(values)
            if not current or current in materials:
                raise ExportError("MTL_DUPLICATE_OR_EMPTY_MATERIAL")
            materials.add(current)
            continue
        if current is None:
            raise ExportError("MTL_MATERIAL_UNDECLARED")
        if command in _MAP_KEYS:
            refs.append(_texture_path(values))
        elif command in {"ka", "kd", "ks", "ke", "tf"}:
            if len(values) not in {1, 3}:
                raise ExportError("MTL_COLOR_SYNTAX_UNSUPPORTED")
            numbers = _numbers(values)
            triple = numbers * 3 if len(numbers) == 1 else numbers
            values_by_material.setdefault(current, {})[command.upper()] = triple
        elif command in {
            "ns",
            "ni",
            "d",
            "tr",
            "illum",
            "pr",
            "pm",
            "ps",
            "pc",
            "pcr",
            "aniso",
            "anisor",
        }:
            if command == "d" and values and values[0] == "-halo":
                values = values[1:]
            if len(values) != 1:
                raise ExportError("MTL_SCALAR_INVALID")
            values_by_material.setdefault(current, {})[command.upper()] = _numbers(values)[0]
        else:
            # Unknown extensions may hide dependencies; never certify them closed.
            raise ExportError("MTL_RECORD_UNSUPPORTED", command)
    if not materials:
        raise ExportError("MTL_EMPTY")
    return FormatInspection(
        "passed",
        tuple(refs),
        details={
            "materials": sorted(materials),
            "material_values": values_by_material,
            "material_values_scope": "declared_Ka/Kd/Ks/Ns/d_only",
        },
    )


def usd_asset_references(text: str, limits: InspectionLimits) -> tuple[str, ...]:
    """Lex asset literals outside strings/comments in canonical USDA from OpenUSD.

    Also usable for diagnostic scanning of USDA, but scanning alone is never
    reported as structure validation. Asset resolver/UDIM syntax is handled by
    the subsequent explicit path policy, not resolved by USD composition.
    """
    if len(text.encode("utf-8")) > limits.max_text_bytes:
        raise ExportError("USD_TEXT_LIMIT")
    references = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "#":
            end = text.find("\n", index)
            index = len(text) if end < 0 else end + 1
        elif char in "\"'":
            delimiter = char * 3 if text.startswith(char * 3, index) else char
            index += len(delimiter)
            while index < len(text) and not text.startswith(delimiter, index):
                index += 2 if text[index] == "\\" else 1
            if index >= len(text):
                raise ExportError("USD_STRING_UNTERMINATED")
            index += len(delimiter)
        elif char == "@":
            delimiter = "@@@" if text.startswith("@@@", index) else "@"
            start = index + len(delimiter)
            end = text.find(delimiter, start)
            if end < 0:
                raise ExportError("USD_ASSET_UNTERMINATED")
            reference = text[start:end]
            if reference:
                references.append(reference)
                if len(references) > limits.max_files:
                    raise ExportError("USD_REFERENCE_LIMIT")
            index = end + len(delimiter)
        else:
            index += 1
    return tuple(dict.fromkeys(references))


class OpenUSDInspector:
    """Read one layer without composing external references or using Stage.Open."""

    def __call__(self, path: Path, limits: InspectionLimits) -> FormatInspection:
        try:
            sdf = importlib.import_module("pxr.Sdf")
            usd_utils = importlib.import_module("pxr.UsdUtils")
        except ImportError:
            return FormatInspection(
                "unavailable", reference_state="unavailable", reason_code="OPENUSD_NOT_INSTALLED"
            )
        try:
            path = Path(path)
            before = file_record(path, limits)
            layer = sdf.Layer.OpenAsAnonymous(str(path))
            if layer is None:
                raise ExportError("USD_LAYER_INVALID")
            references = {}
            records = asset_paths = asset_text_bytes = 0
            callback_error = None

            def refuse(reason):
                nonlocal callback_error
                callback_error = ExportError(reason)
                raise callback_error

            def visit_spec(_path):
                nonlocal records
                records += 1
                if records > limits.max_records:
                    refuse("USD_RECORD_LIMIT")

            def collect_asset(authored_path):
                nonlocal asset_paths, asset_text_bytes
                if type(authored_path) is not str:
                    refuse("USD_ASSET_PATH_INVALID")
                if authored_path:
                    asset_paths += 1
                    asset_text_bytes += len(authored_path.encode("utf-8"))
                    if asset_paths > limits.max_files:
                        refuse("USD_REFERENCE_LIMIT")
                    if asset_text_bytes > limits.max_text_bytes:
                        refuse("USD_TEXT_LIMIT")
                    references[authored_path] = None
                return authored_path

            try:
                layer.Traverse(sdf.Path.absoluteRootPath, visit_spec)
                # The official visitor returns authored paths, including asset
                # arrays and composition dependencies, without composing a stage.
                # Identity replacement touches only this anonymous in-memory layer;
                # keep empty array entries and never save/export the layer.
                usd_utils.ModifyAssetPaths(layer, collect_asset, True)
            except Exception:
                if callback_error is not None:
                    # May be the caught exception itself; keep its original chaining.
                    raise callback_error  # noqa: B904
                raise
            if callback_error is not None:
                raise callback_error
            if file_record(path, limits) != before:
                raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
            return FormatInspection(
                "passed",
                tuple(references),
                details={
                    "parser": "OpenUSD.Sdf.Layer.OpenAsAnonymous",
                    "asset_path_visitor": "OpenUSD.UsdUtils.ModifyAssetPaths",
                    "spec_count": records,
                    "authored_asset_path_count": asset_paths,
                    "asset_path_text_bytes": asset_text_bytes,
                    "scope": "layer_syntax_and_authored_assets_not_composed_mesh_or_consumer",
                },
            )
        except ExportError:
            raise
        except Exception as exc:
            raise ExportError("USD_LAYER_INVALID") from exc
