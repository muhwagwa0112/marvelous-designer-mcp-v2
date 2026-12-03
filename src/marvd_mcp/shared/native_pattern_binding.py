"""Straight outer-edge readbacks for the dependency-free ordinary dispatcher.

Uses the reviewed GetPatternInputInformation child/point/line schema and the
same endpoint, unique-edge and native-length checks as OutlinePatternObserver.
It accepts design geometry, never caller-authored native observations or units.
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from . import build_qualification as builds
from . import native_call_budget as call_budget
from .codec import canonical_bytes, digest, loads
from .native_dto import serialize

CONTRACT = "straight_outer_edges_v1"
MAX_EDGES = 512
UNIT_EVIDENCE_ID = "md2026-pattern-length-mm-ui-cm-20260922"
CALIBRATED_EXECUTABLE = builds.LEGACY_EXECUTABLE  # Historical public constant, not a selector.
SIGNATURES = builds.PATTERN_SIGNATURES
CREATION_SIGNATURES = {
    "CreatePatternWithPoints": {
        "CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int"
    },
    "SetPatternPieceName": {"SetPatternPieceName(arg0: int, arg1: str) -> None"},
}
CREATION_CONTRACT = "straight_semantic_pattern_creation_v1"


def _signatures(api, expected_signatures):
    for name, expected in expected_signatures.items():
        function = getattr(api, name, None)
        if not callable(function):
            raise ValueError("PATTERN_BINDING_NATIVE_ROUTE_UNAVAILABLE:" + name)
        lines = {
            re.sub(r"^\d+\.\s*", "", line.strip())
            for line in (getattr(function, "__doc__", "") or "").splitlines()
            if re.match(r"^(?:\d+\.\s*)?" + re.escape(name) + r"\(", line.strip())
        }
        if lines != expected:
            raise ValueError("PATTERN_BINDING_SIGNATURE_CHANGED:" + name)


def _unit(contract):
    if (
        type(contract) is not dict
        or contract.get("contract") != CONTRACT
        or contract.get("available") is not True
    ):
        raise ValueError((contract or {}).get("reason_code") or "PATTERN_UNIT_UNQUALIFIED")
    unit = contract.get("unit_binding", {})
    builds.validate_unit_binding(unit)
    return unit


def qualify_creation(api, binding_contract):
    """Advertise a checked route, never a future creation's effect evidence."""
    result = {
        "contract": CREATION_CONTRACT,
        "available": False,
        "binding_contract": CONTRACT,
        "effect_verified": False,
        "required_methods": sorted({**SIGNATURES, **CREATION_SIGNATURES}),
    }
    try:
        unit = _unit(binding_contract)
        _signatures(api, {**SIGNATURES, **CREATION_SIGNATURES})
        result.update(available=True, reason_code=None, unit_binding=unit)
    except (ValueError, TypeError, AttributeError) as error:
        result["reason_code"] = str(error)
    return result


def executable_build(executable_path):
    """Read the running image's Windows version resource, as InstanceIdentity does."""
    import ctypes
    from ctypes import wintypes

    class FixedVersion(ctypes.Structure):
        _fields_ = [
            (name, wintypes.DWORD)
            for name in (
                "signature",
                "structure_version",
                "file_version_ms",
                "file_version_ls",
                "product_version_ms",
                "product_version_ls",
                "flags_mask",
                "flags",
                "os",
                "type",
                "subtype",
                "date_ms",
                "date_ls",
            )
        ]

    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [
        wintypes.LPCVOID,
        wintypes.LPCWSTR,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.UINT),
    ]
    version.VerQueryValueW.restype = wintypes.BOOL
    size = version.GetFileVersionInfoSizeW(str(executable_path), None)
    if not 0 < size <= 1024 * 1024:
        raise OSError("Running process image version unavailable")
    buffer = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(executable_path), 0, size, buffer):
        raise OSError("Running process image version unreadable")
    pointer, length = wintypes.LPVOID(), wintypes.UINT()
    if (
        not version.VerQueryValueW(buffer, "\\", ctypes.byref(pointer), ctypes.byref(length))
        or not pointer
        or length.value < ctypes.sizeof(FixedVersion)
    ):
        raise OSError("Running process image fixed version unavailable")
    observed = ctypes.cast(pointer, ctypes.POINTER(FixedVersion)).contents
    if observed.signature != 0xFEEF04BD:
        raise OSError("Running process image fixed version invalid")
    return ".".join(
        str(value)
        for value in (
            observed.file_version_ms >> 16,
            observed.file_version_ms & 0xFFFF,
            observed.file_version_ls >> 16,
            observed.file_version_ls & 0xFFFF,
        )
    )


def qualify(api, executable_path, *, md_build, python_abi):
    """Actual process image and getter spellings qualify existing 2D unit evidence."""
    try:
        path = Path(executable_path)
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
        observed = {}
        for name in SIGNATURES:
            function = getattr(api, name, None)
            if not callable(function):
                raise ValueError("PATTERN_BINDING_NATIVE_ROUTE_UNAVAILABLE:" + name)
            observed["pattern_api", name] = {
                re.sub(r"^\d+\.\s*", "", line.strip())
                for line in (getattr(function, "__doc__", "") or "").splitlines()
                if re.match(r"^(?:\d+\.\s*)?" + re.escape(name) + r"\(", line.strip())
            }
        selected = builds.select_build_contract(
            "pattern_2d_linear",
            executable_sha256=checksum.hexdigest(),
            md_build=md_build,
            python_abi=python_abi,
            signatures=observed,
            source=builds.source_contract(),
        )
        result = {
            "contract": CONTRACT,
            "available": True,
            "reason_code": None,
            "unit_binding": {
                **selected["calibration"],
                "evidence_id": selected["evidence_id"],
                "executable_sha256": checksum.hexdigest(),
                "md_build": md_build,
                "python_abi": python_abi,
                "build_qualification": selected["binding"],
            },
        }
        _unit(result)
        return result
    except (ValueError, OSError, TypeError) as error:
        return {
            "contract": CONTRACT,
            "available": False,
            "reason_code": str(error)
            if isinstance(error, ValueError)
            else "PATTERN_UNIT_EXECUTABLE_OBSERVATION_UNAVAILABLE",
        }


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e9:
        raise ValueError("PATTERN_BINDING_NONFINITE_GEOMETRY")
    return float(value)


def _point(value):
    if type(value) not in (list, tuple) or len(value) != 2:
        raise ValueError("PATTERN_BINDING_POINT_INVALID")
    return tuple(_number(x) for x in value)


def _index(value):
    if type(value) is int and 0 <= value <= 16384:
        return value
    if type(value) is str and re.fullmatch(r"0|[1-9][0-9]*", value) and int(value) <= 16384:
        return int(value)
    raise ValueError("NATIVE_GEOMETRY_INDEX_INVALID")


def _rows(value, count_key, index_key):
    if (
        type(value) is not list
        or not value
        or type(value[0]) is not dict
        or set(value[0]) != {count_key}
    ):
        raise ValueError("NATIVE_GEOMETRY_COUNT_HEADER_INVALID")
    count, rows = _index(value[0][count_key]), value[1:]
    if (
        len(rows) != count
        or any(type(row) is not dict or index_key not in row for row in rows)
        or [_index(row[index_key]) for row in rows] != list(range(count))
    ):
        raise ValueError("NATIVE_GEOMETRY_ROW_COUNT_OR_ORDER_MISMATCH")
    return rows


def _distance(first, second):
    return math.hypot(first[0] - second[0], first[1] - second[1])


def _catalog(api, *, expected_count=None):
    count = api.GetPatternCount()
    if type(count) is not int or not 0 <= count <= 4096:
        raise ValueError("PATTERN_BINDING_CATALOG_INVALID")
    if expected_count is not None and count != expected_count:
        raise ValueError("PATTERN_BINDING_CATALOG_COUNT_CHANGED")
    names = [api.GetPatternPieceName(index) for index in range(count)]
    if any(type(name) is not str for name in names):
        raise ValueError("PATTERN_BINDING_CATALOG_INVALID")
    return names


_JS_MAX_SAFE_INT = (1 << 53) - 1


def _identity(value):
    if (
        type(value) is not dict
        or type(value.get("instance")) is not dict
        or not value["instance"]
        or type(value.get("document_id")) is not str
        or not value["document_id"]
        or type(value.get("document_epoch")) is not int
        or value["document_epoch"] < 0
        or type(value.get("plugin_generation")) is not str
        or not value["plugin_generation"]
    ):
        raise ValueError("PATTERN_BINDING_SOURCE_IDENTITY_UNAVAILABLE")
    return loads(
        canonical_bytes(
            {
                key: value[key]
                for key in ("instance", "document_id", "document_epoch", "plugin_generation")
            }
        )
    )


def decode_binding(raw):
    """Accept either a binding dict or an opaque canonical JSON binding_token string."""
    if type(raw) is dict:
        return raw
    if type(raw) is str and raw.strip():
        try:
            parsed = loads(raw)
        except Exception:
            return None
        return parsed if type(parsed) is dict else None
    return None


def matches_previous_binding(previous, live_source) -> bool:
    """Verify a returned pattern binding matches live scope and observation_sha256.

    Windows FILETIME process_start_time values are 18-digit integers (> 2^53 - 1)
    that JavaScript/JSON MCP clients round to the nearest IEEE-754 float64 when
    echoed back across tool boundaries. When pid and the 128-bit
    plugin_session_nonce match identically and the echoed process_start_time is
    the exact float64 rounding (or exact decimal string) of the live value,
    restore the exact live integer and verify observation_sha256 against it.
    Forging or tampering still fails SHA-256 verification identically.
    """
    if type(previous) is not dict:
        return False
    expected_sha = previous.get("observation_sha256")
    if type(expected_sha) is not str or not expected_sha:
        return False
    scope = _identity(live_source)
    candidate = previous
    try:
        prev_identity = _identity(previous)
    except ValueError:
        prev_identity = None
    if prev_identity != scope:
        prev_inst = previous.get("instance")
        live_inst = scope["instance"]
        live_pst = live_inst.get("process_start_time")
        prev_pst = prev_inst.get("process_start_time") if type(prev_inst) is dict else None
        if (
            type(prev_inst) is dict
            and type(live_pst) is int
            and live_pst > _JS_MAX_SAFE_INT
            and prev_inst.get("pid") == live_inst.get("pid")
            and type(live_inst.get("plugin_session_nonce")) is str
            and bool(live_inst.get("plugin_session_nonce"))
            and prev_inst.get("plugin_session_nonce") == live_inst.get("plugin_session_nonce")
            and (
                (type(prev_pst) is int and float(prev_pst) == float(live_pst))
                or (type(prev_pst) is float and prev_pst == float(live_pst))
                or (type(prev_pst) is str and prev_pst == str(live_pst))
            )
        ):
            restored_inst = {**prev_inst, "process_start_time": live_pst}
            candidate = {**previous, "instance": restored_inst}
            try:
                if _identity(candidate) != scope:
                    return False
            except ValueError:
                return False
        else:
            return False
    body = {key: value for key, value in candidate.items() if key != "observation_sha256"}
    return expected_sha == digest(body)


def _design(kwargs):
    if (
        type(kwargs) is not dict
        or set(kwargs) - {"pattern_index", "panel_id", "name", "paths", "tolerance_mm"}
        or type(kwargs.get("pattern_index")) is not int
        or kwargs["pattern_index"] < 0
        or any(
            type(kwargs.get(key)) is not str or not kwargs[key].strip() or "\0" in kwargs[key]
            for key in ("panel_id", "name")
        )
    ):
        raise ValueError("PATTERN_BINDING_INPUT_INVALID")
    tolerance = _number(kwargs.get("tolerance_mm", 0.001))
    if not 0 < tolerance <= 0.001:
        raise ValueError("PATTERN_BINDING_TOLERANCE_INVALID")
    paths = kwargs.get("paths")
    if (
        type(paths) is not list
        or len(paths) != 1
        or type(paths[0]) is not dict
        or set(paths[0]) != {"id", "closed", "edges"}
        or paths[0]["id"] != "outline"
        or paths[0]["closed"] is not True
    ):
        raise ValueError("PATTERN_BINDING_STRAIGHT_OUTLINE_ONLY")
    edges = paths[0]["edges"]
    if type(edges) is not list or not 3 <= len(edges) <= MAX_EDGES:
        raise ValueError("PATTERN_BINDING_EDGE_BUDGET_INVALID")
    checked = []
    for edge in edges:
        if (
            type(edge) is not dict
            or set(edge) != {"id", "start_mm", "end_mm"}
            or type(edge["id"]) is not str
            or not edge["id"]
        ):
            raise ValueError("PATTERN_BINDING_EDGE_INVALID")
        first, second = _point(edge["start_mm"]), _point(edge["end_mm"])
        if _distance(first, second) <= tolerance:
            raise ValueError("PATTERN_BINDING_EDGE_DEGENERATE")
        checked.append((edge["id"], first, second))
    if len({edge[0] for edge in checked}) != len(checked):
        raise ValueError("PATTERN_BINDING_LOGICAL_EDGE_AMBIGUOUS")
    if any(edge[2] != checked[(index + 1) % len(checked)][1] for index, edge in enumerate(checked)):
        raise ValueError("PATTERN_BINDING_DESIGN_NOT_CLOSED")
    return checked, tolerance


def observation_calls(pattern_count, edge_count):
    """Source route bound, not an assertion that calls actually happened."""
    return 2 * pattern_count + 4 + 2 * edge_count


def observe(kwargs, api, *, contract, source, budget=None, expected_catalog=None):
    """Native reads remain inside the caller's already admitted dispatch context."""
    result = {
        "status": "precondition_failed",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "unavailable",
        "success_scope": "not_confirmed",
        "native_started": False,
        "binding_contract": CONTRACT,
    }
    counter, started_at = None, 0
    try:
        kwargs, api, counter = call_budget.prepare(kwargs, api, budget=budget)
        started_at = counter.used
        design, tolerance = _design(kwargs)
        unit = _unit(contract)
        before = _identity(source())
        catalog = _catalog(
            api, expected_count=len(expected_catalog) if expected_catalog is not None else None
        )
        if expected_catalog is not None and catalog != expected_catalog:
            raise ValueError("PATTERN_BINDING_TARGET_STALE")
        index = kwargs["pattern_index"]
        if (
            index >= len(catalog)
            or catalog[index] != kwargs["name"]
            or catalog.count(kwargs["name"]) != 1
        ):
            raise ValueError("PATTERN_BINDING_TARGET_STALE")
        raw = api.GetPatternInputInformation(index)
        parsed = loads(raw) if type(raw) is str else loads(canonical_bytes(raw))
        patterns = parsed.get("Pattern InputInformation") if type(parsed) is dict else None
        if type(patterns) is not list or len(patterns) != 1 or type(patterns[0]) is not dict:
            raise ValueError("INDEXED_PATTERN_RESPONSE_REQUIRED")
        pattern = patterns[0]
        if pattern.get("Pattern name") != kwargs["name"]:
            raise ValueError("PATTERN_BINDING_TARGET_STALE")
        children = pattern.get("Children Information")
        if (
            type(children) is not list
            or len(children) != 2
            or type(children[0]) is not dict
            or set(children[0]) != {"Children shape count"}
            or type(children[1]) is not dict
            or children[1].get("Shape type") != "Base Line"
        ):
            raise ValueError("PATTERN_BINDING_STRAIGHT_OUTLINE_ONLY")
        base = children[1]
        address = _index(base.get("Shape index"))
        points = _rows(base.get("PointList"), "Point count", "Point index")
        lines = _rows(base.get("LineList"), "Line count", "Line index")
        if len(points) != len(design) or len(lines) != len(points):
            raise ValueError("PATTERN_BINDING_EDGE_INVENTORY_MISMATCH")
        native = []
        for number, line in enumerate(lines):
            if line.get("Line type") != "Straight type":
                raise ValueError("PATTERN_BINDING_CURVE_UNQUALIFIED")
            a, b = points[number], points[(number + 1) % len(points)]
            first, second = (
                _point([a["Point positionX"], a["Point positionY"]]),
                _point([b["Point positionX"], b["Point positionY"]]),
            )
            length = _number(line["Line length"])
            if length <= 0 or abs(_distance(first, second) - length) > tolerance:
                raise ValueError("OUTLINE_LENGTH_POINT_MISMATCH")
            # Both outer-segment and explicit native-shape overloads must agree.
            for args in ((index, number), (index, address, number)):
                if abs(_number(api.GetLineLength(*args)) - length) > tolerance:
                    raise ValueError("OUTLINE_NATIVE_LENGTH_UNVERIFIED")
            native.append((number, first, second, length))
        edges, used = {}, set()
        for edge_id, first, second in design:
            matches = []
            for number, start, end, length in native:
                forward = (
                    _distance(first, start) <= tolerance and _distance(second, end) <= tolerance
                )
                reverse = (
                    _distance(first, end) <= tolerance and _distance(second, start) <= tolerance
                )
                if forward != reverse and abs(_distance(first, second) - length) <= tolerance:
                    matches.append((number, forward, length))
            if len(matches) != 1 or matches[0][0] in used:
                raise ValueError("NATIVE_EDGE_MAP_AMBIGUOUS_OR_UNRESOLVED")
            number, forward, length = matches[0]
            used.add(number)
            edges[edge_id] = {
                "pattern_index": index,
                "child_index": None,
                "segment_index": number,
                "native_forward": forward,
                "length_mm": length,
            }
        if len({edge["native_forward"] for edge in edges.values()}) != 1:
            raise ValueError("PATTERN_BINDING_DIRECTION_INCONSISTENT")
        confirmed = api.GetPatternInputInformation(index)
        if (
            digest(confirmed) != digest(raw)
            or _catalog(api, expected_count=len(catalog)) != catalog
            or _identity(source()) != before
        ):
            raise ValueError("PATTERN_BINDING_SOURCE_CHANGED_DURING_OBSERVATION")
        binding = {
            "schema_version": 1,
            "panel_id": kwargs["panel_id"],
            "pattern_index": index,
            "name": kwargs["name"],
            **before,
            "unit_binding": unit,
            "design_paths": loads(canonical_bytes(kwargs["paths"])),
            "native_geometry_sha256": digest(parsed),
            "paths": {"outline": {"edges": edges}},
        }
        binding["observation_sha256"] = digest(binding)
        result.update(
            status="ok",
            postcondition_state="passed",
            success_scope="semantic_edge_readback",
            binding=binding,
            binding_token=canonical_bytes(binding).decode("utf-8"),
        )
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OSError,
        RuntimeError,
    ) as error:
        result.update(
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "PATTERN_BINDING_NATIVE_READ_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result["native_started"] = counter.used > started_at
            result[call_budget.RESULT] = counter.to_dict()
    return result


def create(kwargs, api, *, contract, source, budget=None):
    """Create once, name only a proved new index, then bind actual geometry.

    A native mutation exception/invalid return is an unknown outcome, even if a
    later catalogue appears unchanged. Never delete, retry, or guess an index.
    """
    from .authoring_edits import _area, _safe_polygon

    calls, mutation_entered = [], False
    counter = None
    result = {
        "status": "precondition_failed",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "unavailable",
        "success_scope": "not_confirmed",
        "native_started": False,
        "native_calls": calls,
        "cleanup": "not_attempted",
        "automatic_retry_allowed": False,
    }

    class RecordedApi:
        @property
        def _marvd_native_call_budget(self):
            return counter

        def __getattr__(self, name):
            native = getattr(api, name)

            def call(*args):
                nonlocal mutation_entered
                counter.ensure(1)
                row = {"function": name, "args": serialize(list(args)), "state": "entered"}
                calls.append(row)
                result["native_started"] = True
                if name in CREATION_SIGNATURES:
                    mutation_entered = True
                try:
                    value = native(*args)
                    row.update(state="returned", value=serialize(value))
                    return value
                except Exception as error:
                    row.update(
                        state="raised", error_type=type(error).__name__, error=str(error)[:240]
                    )
                    raise

            call.__doc__ = getattr(native, "__doc__", None)
            return call

    try:
        kwargs, api, counter = call_budget.prepare(kwargs, api, budget=budget)
        if type(kwargs) is not dict or set(kwargs) - {"panel_id", "name", "paths", "tolerance_mm"}:
            raise ValueError("SEMANTIC_CREATION_INPUT_INVALID")
        design, _ = _design({**kwargs, "pattern_index": 0})
        points = [edge[1] for edge in design]
        if not _safe_polygon(points, 1 if _area(points) > 0 else -1):
            raise ValueError("SEMANTIC_CREATION_OUTLINE_INVALID")
        _unit(contract)
        _signatures(api, {**SIGNATURES, **CREATION_SIGNATURES})
        before = _identity(source())
        recorded = RecordedApi()
        old_catalog = _catalog(recorded)
        result["before_catalog"] = old_catalog
        if len(old_catalog) >= 4096:
            raise ValueError("SEMANTIC_CREATION_CATALOG_LIMIT_REACHED")
        if kwargs["name"] in old_catalog:
            raise ValueError("SEMANTIC_CREATION_NAME_NOT_UNIQUE")
        if _identity(source()) != before:
            raise ValueError("PATTERN_BINDING_SOURCE_CHANGED_DURING_OBSERVATION")
        # Count/append/name/catalogue plus the whole nested binding observation.
        # Post-mutation catalogue reads reject an unexpected count before
        # iterating names, so a native anomaly cannot overrun this reservation.
        new_count = len(old_catalog) + 1
        counter.ensure(
            1 + (1 + new_count) + 1 + (1 + new_count) + observation_calls(new_count, len(design))
        )
        value = recorded.CreatePatternWithPoints([(x, y, 0) for x, y in points])
        if type(value) is not int or value < len(old_catalog):
            raise ValueError("SEMANTIC_CREATION_NEW_INDEX_UNCONFIRMED")
        result["native_created_index"] = value
        after_create = _catalog(recorded, expected_count=new_count)
        result["after_create_catalog"] = after_create
        if (
            len(after_create) != len(old_catalog) + 1
            or after_create[:-1] != old_catalog
            or value != len(old_catalog)
        ):
            raise ValueError("SEMANTIC_CREATION_CATALOG_DELTA_UNCONFIRMED")
        if _identity(source()) != before:
            raise ValueError("PATTERN_BINDING_SOURCE_CHANGED_DURING_OBSERVATION")
        returned = recorded.SetPatternPieceName(value, kwargs["name"])
        if returned is not None:
            raise ValueError("SEMANTIC_CREATION_NAME_RETURN_INVALID")
        renamed = _catalog(recorded, expected_count=new_count)
        result["after_name_catalog"] = renamed
        if renamed != [*old_catalog, kwargs["name"]] or _identity(source()) != before:
            raise ValueError("SEMANTIC_CREATION_NAME_READBACK_FAILED")
        observed = observe(
            {**kwargs, "pattern_index": value},
            recorded,
            contract=contract,
            source=source,
            expected_catalog=[*old_catalog, kwargs["name"]],
        )
        result["binding_readback"] = observed
        if observed["status"] != "ok" or _identity(source()) != before:
            raise ValueError(observed.get("reason_code") or "SEMANTIC_CREATION_BINDING_UNCONFIRMED")
        result.update(
            status="ok",
            effect_state="applied",
            changed=True,
            postcondition_state="passed",
            success_scope="semantic_pattern_creation_readback",
            pattern_index=value,
            binding=observed["binding"],
            binding_token=observed["binding_token"],
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation_entered else "precondition_failed",
            effect_state="unknown" if mutation_entered else "none",
            changed=mutation_entered,
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "SEMANTIC_CREATION_NATIVE_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result[call_budget.RESULT] = counter.to_dict()
    return result
