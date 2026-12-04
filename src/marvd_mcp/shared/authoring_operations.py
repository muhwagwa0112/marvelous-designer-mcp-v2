"""Stdlib-only authoring workflows, run once on the dispatcher's native thread.

execute(name, kwargs, load_module) returns a JSON-compatible result. The loader
must accept ApiTypes as well as native API module names (importlib.import_module
does). These operations never retry, roll back, save, or reorder avatars.
"""

import hashlib
import json
import math
import shlex
from pathlib import Path

_OWNER_CAVEAT = (
    "In the observed build the arrangement API belongs to the last loaded avatar; "
    "the UI selection dropdown does not establish that owner. Avatar list order "
    "does not prove load order. No avatar is reordered or reimported here."
)
_PLACEMENT_CAVEAT = (
    "Native calls and metadata do not verify physical placement, fit, collision, or simulation."
)
_MAX_OBJ_BYTES = 256 * 1024 * 1024
_MAX_MTL_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_MTL_BYTES = 32 * 1024 * 1024
_MAX_LINE_CHARS = 64 * 1024
_MAX_DEPENDENCIES = 4096


def _method(module, name):
    function = getattr(module, name, None)
    if not callable(function):
        raise ValueError("Required native method unavailable: " + name)
    return function


def _integer(value, label, minimum=-(2**31)):
    if type(value) is not int or not minimum <= value < 2**31:
        raise ValueError(label + " must be a native 32-bit integer")
    return value


def _label(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + " must be a nonempty string")
    return value


def _fingerprint(value):
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _avatars(load_module):
    """Preserve unsupported or failed optional observations without fabricating []."""
    result = {"count": None, "names": None, "errors": {}}
    try:
        module = load_module("export_api")
    except Exception as error:
        result["errors"]["export_api"] = str(error)
        return result
    for key, name in (("count", "GetAvatarCount"), ("names", "GetAvatarNameList")):
        try:
            value = _method(module, name)()
            if key == "count":
                _integer(value, name, 0)
            elif not isinstance(value, list) or any(type(v) is not str for v in value):
                raise ValueError("GetAvatarNameList must return a list of strings")
            result[key] = value
        except Exception as error:
            result["errors"][name] = str(error)
    return result


def _avatar_change(before, after):
    available = [
        key for key in ("count", "names") if before[key] is not None and after[key] is not None
    ]
    if any(before[key] != after[key] for key in available):
        return True
    return False if len(available) == 2 else None


def _catalog(pattern_api):
    rows = _method(pattern_api, "GetArrangementList")()
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("GetArrangementList did not return a list of objects")
    return rows


def _styles(function):
    raw = function()
    rows = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(rows, list):
        raise ValueError("GetTrimStyleListWithIndex did not return a JSON list")
    indices = set()
    for row in rows:
        if not isinstance(row, dict) or "Index" not in row or "Name" not in row:
            raise ValueError("Trim catalog entries require Index and Name")
        index = _integer(row["Index"], "trim style Index", 0)
        _label(row["Name"], "trim style Name")
        if index in indices:
            raise ValueError("Trim style indices are ambiguous")
        indices.add(index)
    return {"raw": raw, "catalog": rows}


def _records(path, material=False):
    """Stream only dependency directives; vertices/faces never enter shlex."""
    limit = _MAX_MTL_BYTES if material else _MAX_OBJ_BYTES
    if path.stat().st_size > limit:
        raise ValueError("Dependency preflight file-size limit exceeded: " + str(path))
    pending = ""
    references = 0
    # Exporters often write legacy-codepage group/comment text. Undecodable bytes
    # must not reject the file; a damaged dependency name resolves as missing.
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for line in iter(lambda: stream.readline(_MAX_LINE_CHARS + 1), ""):
            if len(line) > _MAX_LINE_CHARS:
                raise ValueError("OBJ/MTL line-length limit exceeded: " + str(path))
            line = pending + line.rstrip("\r\n")
            if len(line) > _MAX_LINE_CHARS:
                raise ValueError("OBJ/MTL continued-line limit exceeded: " + str(path))
            head = line.split(None, 1)
            key = head[0].lower() if head else ""
            relevant = (
                (key.startswith("map_") or key in {"bump", "disp", "decal", "refl", "norm"})
                if material
                else key == "mtllib"
            )
            if not relevant:
                continue
            if line.endswith("\\"):
                pending = line[:-1] + " "
                continue
            pending = ""
            references += 1
            if references > _MAX_DEPENDENCIES:
                raise ValueError("OBJ/MTL dependency-directive limit exceeded: " + str(path))
            lexer = shlex.shlex(line, posix=True)
            lexer.whitespace_split = True
            lexer.escape = ""
            tokens = list(lexer)
            if tokens:
                yield tokens
    if pending:
        raise ValueError("Unterminated OBJ/MTL continuation: " + str(path))


def _texture_reference(tokens):
    fixed = {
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
        "-colorspace": 1,
    }
    index = 0
    while index < len(tokens) and tokens[index].startswith("-"):
        option = tokens[index].lower()
        index += 1
        if option in {"-o", "-s", "-t"}:
            start = index
            while index < len(tokens) and index - start < 3:
                try:
                    float(tokens[index])
                except ValueError:
                    break
                index += 1
            if start == index:
                raise ValueError("MTL texture option requires numeric values: " + option)
        elif option in fixed:
            index += fixed[option]
        else:
            raise ValueError("Unsupported MTL texture option: " + option)
    if index >= len(tokens):
        raise ValueError("MTL texture reference has no filename")
    return " ".join(tokens[index:])


def _dependencies(path):
    dependencies = [{"kind": "obj", "path": str(path), "exists": path.is_file()}]
    if not path.is_file():
        return dependencies
    material_paths = set()
    for tokens in _records(path):
        if tokens[0].lower() != "mtllib":
            continue
        if len(tokens) < 2:
            raise ValueError("OBJ mtllib has no filename")
        references = tokens[1:]
        # Some exporters use an unquoted MTL filename containing spaces.
        joined = path.parent / " ".join(references)
        if len(references) > 1 and joined.is_file():
            references = [" ".join(references)]
        for reference in references:
            material = (path.parent / reference).resolve()
            if material not in material_paths:
                material_paths.add(material)
                dependencies.append(
                    {
                        "kind": "mtl",
                        "path": str(material),
                        "source": str(path),
                        "exists": material.is_file(),
                    }
                )
                if len(dependencies) > _MAX_DEPENDENCIES:
                    raise ValueError("OBJ dependency-count limit exceeded")
    material_bytes = 0
    for material in sorted(material_paths):
        if not material.is_file():
            continue
        material_bytes += material.stat().st_size
        if material_bytes > _MAX_TOTAL_MTL_BYTES:
            raise ValueError("Total MTL preflight size exceeds 32 MiB")
        for tokens in _records(material, material=True):
            key = tokens[0].lower()
            if key.startswith("map_") or key in {"bump", "disp", "decal", "refl", "norm"}:
                texture = (material.parent / _texture_reference(tokens[1:])).resolve()
                dependencies.append(
                    {
                        "kind": "texture",
                        "path": str(texture),
                        "source": str(material),
                        "exists": texture.is_file(),
                    }
                )
                if len(dependencies) > _MAX_DEPENDENCIES:
                    raise ValueError("OBJ dependency-count limit exceeded")
    return dependencies


def _import_obj_trim(kwargs, load_module, result):
    path = Path(_label(kwargs.get("path"), "path"))
    if not path.is_absolute() or path.suffix.lower() != ".obj":
        raise ValueError("path must be an absolute local OBJ path")
    path = path.resolve()
    scale = kwargs.get("scale", 1.0)
    if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
        raise ValueError("scale must be positive and finite; 1.0 uses native millimetres")
    result.update(
        path=str(path),
        scale=float(scale),
        instance_verified=False,
        placement_verified=False,
        caveats=["Trim style catalog creation does not verify a trim instance or its placement."],
    )
    result["dependencies"] = _dependencies(path)
    missing = [row["path"] for row in result["dependencies"] if not row["exists"]]
    if missing:
        result["missing_dependencies"] = missing
        raise ValueError("OBJ dependencies are missing; no import attempted")
    importer = _method(load_module("import_api"), "ImportFileW")
    style_reader = _method(load_module("utility_api"), "GetTrimStyleListWithIndex")
    options = _method(load_module("ApiTypes"), "ImportExportOption")()
    fields = {
        "ImportObjectType": 1,
        "bAdd": True,
        "bAddArrangementPoints": False,
        "bAutoTranslate": False,
        "bMoveGarment": False,
        "scale": float(scale),
        "axisX": 0,
        "axisY": 1,
        "axisZ": 2,
        "bInvertX": False,
        "bInvertY": False,
        "bInvertZ": False,
    }
    for field, value in fields.items():
        if field not in dir(options):
            raise ValueError("ImportExportOption field unavailable: " + field)
        setattr(options, field, value)
        retained = getattr(options, field)
        matches = (
            (
                isinstance(retained, (int, float))
                and not isinstance(retained, bool)
                and math.isfinite(retained)
                and retained > 0
                and math.isclose(retained, value, rel_tol=1e-6)
            )
            if field == "scale"
            else retained == value
        )
        if not matches:
            raise ValueError("ImportExportOption field was not retained: " + field)
    result["options"] = fields
    result["changed_basis"] = "observed_trim_catalog_or_avatar_delta"
    result["styles_before"] = _styles(style_reader)
    result["avatars_before"] = _avatars(load_module)
    result.update(native_started=True, effect_state="unknown")
    result["mutation_state"] = "possible"
    result["phase"] = "ImportFileW"
    native_error = None
    try:
        result["native_result"] = importer(str(path), options)
    except Exception as error:
        native_error = str(error)
        result["native_error"] = native_error
    # Observation only: even a False/exception can accompany partial native effects.
    result["phase"] = "import_readback"
    result["avatars_after"] = _avatars(load_module)
    result["avatar_changed"] = _avatar_change(result["avatars_before"], result["avatars_after"])
    if result["avatar_changed"] is True:
        result.update(changed=True, effect_state="partial")
    result["styles_after"] = _styles(style_reader)
    before = result["styles_before"]["catalog"]
    after = result["styles_after"]["catalog"]
    previous = {row["Index"]: row for row in before}
    current = {row["Index"]: row for row in after}
    added = [row for row in after if row["Index"] not in previous]
    removed = [row for row in before if row["Index"] not in current]
    changed = [row for row in after if row["Index"] in previous and row != previous[row["Index"]]]
    result.update(
        styles_added=added,
        styles_removed=removed,
        styles_changed=changed,
        style_creation_observed=bool(added),
        catalog_changed=previous != current,
    )
    if previous != current or result["avatar_changed"] is True:
        result["mutation_state"] = "observed"
        result.update(changed=True, effect_state="partial")
    if result["avatar_changed"] is None:
        result["caveats"].append(
            "Avatar changes could not be fully determined from the available getters."
        )
    if native_error is not None:
        result.update(
            status="unknown_outcome", reason_code="IMPORT_NATIVE_EXCEPTION", error=native_error
        )
    elif result.get("native_result") is False:
        result.update(
            status="error", reason_code="IMPORT_NATIVE_FALSE", error="ImportFileW returned False"
        )
    elif result.get("native_result") is not True:
        result.update(
            status="unknown_outcome",
            reason_code="IMPORT_RETURN_UNEXPECTED",
            error="ImportFileW did not return a documented bool",
        )
    elif result["avatar_changed"] is True:
        result.update(
            status="error",
            reason_code="IMPORT_AVATAR_CHANGED",
            error="Unexpected avatar changes accompanied the trim import",
        )
    elif added and not removed and not changed:
        result.update(
            status="ok",
            evidence="trim_style_catalog_creation",
            effect_state="applied",
            postcondition_state="passed",
            effect_scope="trim_style_catalog_only",
        )
    else:
        result.update(
            status="unknown_outcome",
            reason_code="TRIM_STYLE_CREATION_UNCONFIRMED",
            error="No unambiguous trim style creation; instance creation is unverified",
        )


def _arrangement_context(load_module, result):
    rows = _catalog(load_module("pattern_api"))
    result.update(
        arrangements=rows,
        catalog_fingerprint=_fingerprint(rows),
        avatars=_avatars(load_module),
        owner_verified=False,
        caveats=[_OWNER_CAVEAT, _PLACEMENT_CAVEAT],
    )
    result["supported"] = bool(rows)
    result["status"] = "ok" if rows else "precondition_failed"
    if not rows:
        result["reason_code"] = "ARRANGEMENT_CATALOG_EMPTY_UNSUPPORTED"
        result["error"] = (
            "The active arrangement API catalog is empty; arrangement is unsupported in this "
            "context"
        )


def _pattern_identity(pattern_api, index, name):
    count = _integer(_method(pattern_api, "GetPatternCount")(), "pattern count", 0)
    if index >= count:
        raise ValueError("pattern_index is no longer present")
    getter = _method(pattern_api, "GetPatternPieceName")
    names = [getter(i) for i in range(count)]
    if names[index] != name or names.count(name) != 1:
        raise ValueError("pattern_name must uniquely match the current pattern_index")


def _arrange_pattern(kwargs, load_module, result):
    index = _integer(kwargs.get("pattern_index"), "pattern_index", 0)
    name = _label(kwargs.get("pattern_name"), "pattern_name")
    arrangement = _label(kwargs.get("arrangement_name"), "arrangement_name")
    position = kwargs.get("position")
    if not isinstance(position, (list, tuple)) or len(position) != 3:
        raise ValueError("position must explicitly contain [positionX, positionY, offset]")
    position = [_integer(v, "position component") for v in position]
    orientation = _integer(kwargs.get("orientation"), "orientation")
    shape = kwargs.get("shape")
    if shape not in ("Flat", "Curved"):
        raise ValueError("shape must explicitly be Flat or Curved")
    expected = kwargs.get("expected_catalog_fingerprint")
    if expected is not None:
        _label(expected, "expected_catalog_fingerprint")
    pattern_api = load_module("pattern_api")
    methods = {
        key: _method(pattern_api, key)
        for key in (
            "SetArrangement",
            "SetArrangementOrientation",
            "SetArrangementPosition",
            "SetArrangementShapeStyle",
        )
    }
    identity_reader = _method(pattern_api, "GetPatternPieceName")
    result.update(
        pattern_index=index,
        pattern_name=name,
        arrangement_name=arrangement,
        position=position,
        orientation=orientation,
        shape=shape,
        placement_verified=False,
        owner_verified=False,
        caveats=[_OWNER_CAVEAT, _PLACEMENT_CAVEAT],
        steps=[],
        commands_completed=False,
    )
    _pattern_identity(pattern_api, index, name)
    _arrangement_context(load_module, result)
    if result["status"] == "precondition_failed":
        return
    result["status"] = "precondition_failed"
    fingerprint = result["catalog_fingerprint"]
    if expected is not None and expected != fingerprint:
        raise ValueError("Arrangement catalog fingerprint changed; no mutation attempted")
    matches = [row for row in result["arrangements"] if row.get("ArrangementName") == arrangement]
    if len(matches) != 1:
        raise ValueError("arrangement_name must resolve uniquely in the current catalog")
    raw_index = matches[0].get("ArrangementIndex")
    if isinstance(raw_index, str) and raw_index.isascii() and raw_index.isdecimal():
        raw_index = int(raw_index)
    arrangement_index = _integer(raw_index, "ArrangementIndex", 0)
    for row in result["arrangements"]:
        other_index = row.get("ArrangementIndex")
        if isinstance(other_index, str) and other_index.isascii() and other_index.isdecimal():
            other_index = int(other_index)
        if row is not matches[0] and other_index == arrangement_index:
            raise ValueError("ArrangementIndex is shared by multiple catalog entries")
    result["arrangement_index"] = arrangement_index
    readback = getattr(pattern_api, "GetArrangementOfPattern", None)
    result["changed_basis"] = "observed_arrangement_metadata_delta_only"
    if callable(readback):
        before = readback(index)
        if not isinstance(before, dict):
            raise ValueError("GetArrangementOfPattern(index) did not return an object")
        result["arrangement_before"] = dict(before)
    else:
        result["caveats"].append(
            "Arrangement metadata readback is unavailable; changed=False does not prove no effect."
        )
    # Recheck identity and catalog immediately before entering the mutation sequence.
    _pattern_identity(pattern_api, index, name)
    latest = _catalog(pattern_api)
    if _fingerprint(latest) != fingerprint:
        raise ValueError("Arrangement catalog changed during preflight; no mutation attempted")
    avatars_now = _avatars(load_module)
    if _avatar_change(result["avatars"], avatars_now) is True:
        raise ValueError("Avatar context changed during preflight; no mutation attempted")
    result["caveats"].append(
        "Identity and catalog checks cannot lock out concurrent native UI changes."
    )
    alternate = "Curved" if shape == "Flat" else "Flat"
    calls = (
        ("SetArrangement", [index, arrangement_index]),
        ("SetArrangementOrientation", [index, orientation]),
        ("SetArrangementPosition", [index] + position),
        ("SetArrangementShapeStyle", [index, alternate]),
        ("SetArrangementShapeStyle", [index, shape]),
    )
    try:
        for method, arguments in calls:
            result.update(native_started=True, effect_state="unknown")
            result["mutation_state"] = "possible"
            result["phase"] = method
            step = {"method": method, "args": arguments, "state": "attempted"}
            result["steps"].append(step)
            value = methods[method](*arguments)
            step.update(native_result=value, state="returned")
            if value is False:
                result.update(
                    status="error",
                    reason_code="ARRANGEMENT_NATIVE_FALSE",
                    error=method + " returned False; earlier changes may remain",
                )
                return
            if value is not None:
                raise RuntimeError(method + " returned an undocumented value; effects are unknown")
        result["commands_completed"] = True
    finally:
        # Read once even after a failed setter; never let observation mask that failure.
        if result["native_started"] and callable(readback):
            try:
                after = readback(index)
                if not isinstance(after, dict):
                    raise ValueError("GetArrangementOfPattern(index) did not return an object")
                result["arrangement_after"] = after
                result["changed"] = after != result["arrangement_before"]
                if result["changed"]:
                    result["effect_state"] = "partial"
                    result["mutation_state"] = "observed"
            except Exception as error:
                result["readback_error"] = str(error)
        if result["native_started"]:
            try:
                observed_name = identity_reader(index)
                result["identity_readback"] = {
                    "pattern_index": index,
                    "expected_pattern_name": name,
                    "pattern_name": observed_name,
                    "matches": observed_name == name,
                }
            except Exception as error:
                result["identity_readback_error"] = str(error)
    result.update(
        status="ok",
        evidence="native_call_sequence_completed",
        mutation_state="calls_completed_effect_unverified",
    )
    # Even different metadata does not establish realization of the requested shape.
    result["effect_state"] = "unknown"
    if "readback_error" in result or "identity_readback_error" in result:
        result.update(
            status="unknown_outcome",
            reason_code="ARRANGEMENT_READBACK_FAILED",
            error="Commands completed but native readback failed",
        )
    elif not result.get("identity_readback", {}).get("matches"):
        result.update(
            status="unknown_outcome",
            reason_code="PATTERN_IDENTITY_CHANGED",
            error="Commands completed but the pattern identity readback differs",
        )


def execute(name, kwargs, load_module):
    """Run import_obj_trim, arrangement_context, or arrange_pattern once.

    import_obj_trim: path, scale=1.0 (native mm).
    arrangement_context: no arguments.
    arrange_pattern: pattern_index, pattern_name (expected unique name),
      arrangement_name, position=[int, int, int], orientation=int,
      shape='Flat'|'Curved', expected_catalog_fingerprint=None.

    A returned status of ok has only the scope stated by evidence/caveats.
    Any failure after a native setter/import was entered preserves steps and
    mutation_state; callers must not automatically retry it.
    """
    result = {
        "operation": name,
        "status": "precondition_failed",
        "phase": "preflight",
        "changed": False,
        "effect_state": "none",
        "native_started": False,
        "mutation_state": "not_attempted",
        "retry_safe": False,
    }
    try:
        if not isinstance(kwargs, dict):
            raise ValueError("workflow kwargs must be an object")
        allowed = {
            "import_obj_trim": {"path", "scale"},
            "arrangement_context": set(),
            "arrange_pattern": {
                "pattern_index",
                "pattern_name",
                "arrangement_name",
                "position",
                "orientation",
                "shape",
                "expected_catalog_fingerprint",
            },
        }
        if name not in allowed:
            raise ValueError("Unknown authoring operation: " + str(name))
        unknown = set(kwargs) - allowed[name]
        if unknown:
            raise ValueError("Unknown workflow arguments: " + ", ".join(sorted(map(str, unknown))))
        if name == "import_obj_trim":
            _import_obj_trim(kwargs, load_module, result)
        elif name == "arrangement_context":
            _arrangement_context(load_module, result)
        elif name == "arrange_pattern":
            _arrange_pattern(kwargs, load_module, result)
        else:
            raise ValueError("Unknown authoring operation: " + str(name))
    except Exception as error:
        result["status"] = "unknown_outcome" if result["native_started"] else "precondition_failed"
        result["reason_code"] = (
            "NATIVE_EFFECT_UNKNOWN" if result["native_started"] else "AUTHORING_PRECONDITION_FAILED"
        )
        result["error"] = str(error)
        result["error_type"] = type(error).__name__
    result["success_scope"] = (
        result.get("effect_scope", result.get("evidence", "native_arrangement_catalog"))
        if result["status"] == "ok"
        else "not_confirmed"
    )
    return result
