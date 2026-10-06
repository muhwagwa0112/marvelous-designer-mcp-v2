"""api_batch: execute many validated native API calls inside MD in ONE dispatch.

Building a garment is hundreds of small calls (create pattern, name it, assign fabric,
particle distance, arrangement, sewing ...). Dispatching each separately costs one full
request/response round trip per call; this runs the whole list in-process.

Each call: {"id": optional str, "module": str, "function": str, "args": [...],
            "kwargs": {...}, "expect": optional}
Arguments may reference earlier results: {"$ref": "<id>"} is replaced by that call's
return value, {"$ref": "<id>", "key": k} by value[k] (k may be an int or a str).
"expect" checks the return value: a literal (e.g. true for AddSeamlinePairGroup), or
{"not": literal}, {"type": "int"|"str"|"bool"|"list"|"dict"|"float"}, {"min": n}.
With stop_on_error (default) the batch stops at the first exception or failed
expectation; earlier calls stay applied (MD has no undo) and are reported.

Time slices: with "budget_ms" the batch returns status "partial" once that much time has
passed after a completed call, with "next_index" and "carry" (the plain JSON values that
later calls still reference). The server dispatches the rest with "start" and "seed", so MD's
UI thread is released every few seconds and no single dispatch approaches its timeout.

This module runs inside Marvelous Designer's Python and must stay dependency-free.
"""

import time

MAX_CALLS = 5000
_TYPES = {
    "int": int,
    "str": str,
    "bool": bool,
    "list": (list, tuple),
    "dict": dict,
    "float": (int, float),
}


def _resolve(value, values):
    if isinstance(value, list):
        return [_resolve(item, values) for item in value]
    if isinstance(value, dict):
        if "$ref" in value and set(value) <= {"$ref", "key"}:
            ref = str(value["$ref"])
            if ref not in values:
                raise KeyError("unresolved $ref " + ref)
            out = values[ref]
            if "key" in value:
                out = out[value["key"]]
            return out
        return {key: _resolve(item, values) for key, item in value.items()}
    return value


def refs_in(value, found=None):
    """Ids referenced by {"$ref": id} anywhere inside value."""
    found = set() if found is None else found
    if isinstance(value, list):
        for item in value:
            refs_in(item, found)
    elif isinstance(value, dict):
        if "$ref" in value and set(value) <= {"$ref", "key"}:
            found.add(str(value["$ref"]))
        else:
            for item in value.values():
                refs_in(item, found)
    return found


def _plain(value, depth=0):
    if depth > 20:
        return False
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_plain(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _plain(v, depth + 1) for k, v in value.items())
    return False


def _hazard(module, function, args):
    """Same rule as the server's modal_hazards, applied to RESOLVED arguments.

    Sewing a line to itself opens MD's modal 'abnormal seamlines' dialog, which blocks MD
    until a person clicks it; $ref arguments can only be compared after resolution.
    """
    if module == "pattern_api" and function == "AddSeamlinePairGroup":
        a = list(args)
        if (len(a) == 6 and a[0] == a[2] and a[1] == a[3]) or (
            len(a) == 8 and a[0] == a[3] and a[1] == a[4] and a[2] == a[5]
        ):
            return "MODAL_HAZARD: refusing to sew a line to itself (MD opens a blocking dialog)"
    if module == "pattern_api" and function == "AddSeamlinePairGroupPartial":
        a = list(args)
        if (len(a) == 10 and a[0] == a[5] and a[1] == a[6]) or (
            len(a) == 12 and a[0] == a[6] and a[1] == a[7] and a[2] == a[8]
        ):
            return "MODAL_HAZARD: refusing to sew a line to itself (MD opens a blocking dialog)"
    return None


def _check(expect, value):
    if isinstance(expect, dict):
        if "not" in expect:
            return value != expect["not"]
        if "type" in expect:
            kind = _TYPES.get(expect["type"])
            if kind is None:
                raise ValueError("unknown expect type " + str(expect["type"]))
            if expect["type"] == "int" and isinstance(value, bool):
                return False
            return isinstance(value, kind)
        if "min" in expect:
            return (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and value >= expect["min"]
            )
        raise ValueError("unknown expectation " + repr(expect))
    return value == expect


def validate(calls):
    if not isinstance(calls, list) or not calls:
        raise ValueError("calls must be a non-empty list")
    if len(calls) > MAX_CALLS:
        raise ValueError(f"at most {MAX_CALLS} calls per batch")
    seen = set()
    for i, call in enumerate(calls):
        if not isinstance(call, dict):
            raise ValueError(f"call {i} must be an object")
        unknown = set(call) - {"id", "module", "function", "args", "kwargs", "expect"}
        if unknown:
            raise ValueError(f"call {i} has unknown keys {sorted(unknown)}")
        cid = str(call.get("id", i))
        if cid in seen:
            raise ValueError("duplicate call id " + cid)
        seen.add(cid)
        if not isinstance(call.get("args", []), list) or not isinstance(
            call.get("kwargs", {}), dict
        ):
            raise ValueError(f"call {i}: args must be a list and kwargs an object")


def _carry(calls, start, values):
    """Plain values of ids that calls[start:] still reference, or None if one is not plain."""
    needed = set()
    for call in calls[start:]:
        refs_in(call.get("args", []), needed)
        refs_in(call.get("kwargs", {}), needed)
    carry = {}
    for ref in needed:
        if ref in values:
            if not _plain(values[ref]):
                return None
            carry[ref] = values[ref]
    return carry


def execute(kwargs, invoke, serialize, clock=time.monotonic):
    """invoke(operation) runs one native call; serialize(value) makes it JSON-safe."""
    calls = kwargs.get("calls")
    validate(calls)
    stop_on_error = kwargs.get("stop_on_error", True) is not False
    keep = kwargs.get("return_values", "all")
    start = kwargs.get("start", 0)
    if type(start) is not int or not 0 <= start < len(calls):
        raise ValueError("start must index a call of this batch")
    budget_ms = kwargs.get("budget_ms")
    if budget_ms is not None and (
        type(budget_ms) not in (int, float) or not 50 <= budget_ms <= 600000
    ):
        raise ValueError("budget_ms must be 50..600000")
    seed = kwargs.get("seed") or {}
    if not isinstance(seed, dict):
        raise ValueError("seed must be an object")
    started = clock()
    values, results = dict(seed), []
    failed_at = None
    succeeded = 0
    attempted = False
    executed = 0
    next_index, carry = None, None
    for i in range(start, len(calls)):
        call = calls[i]
        cid = str(call.get("id", i))
        entry = {"id": cid, "function": call.get("module", "") + "." + call.get("function", "")}
        t0 = clock()
        try:
            args = _resolve(call.get("args", []), values)
            kw = _resolve(call.get("kwargs", {}), values)
            hazard = _hazard(call.get("module"), call.get("function"), args)
            if hazard:
                raise ValueError(hazard)
            attempted = True
            value = invoke(
                {
                    "module": call.get("module"),
                    "function": call.get("function"),
                    "args": args,
                    "kwargs": kw,
                }
            )
            values[cid] = value
            ok = True if "expect" not in call else _check(call["expect"], value)
            entry["ok"] = ok
            if keep == "all" or (keep == "refs" and "id" in call) or not ok:
                entry["value"] = serialize(value)
            if not ok:
                entry["error"] = f"expectation failed: {call['expect']!r}"
        except Exception as error:  # noqa: BLE001 - reported per call
            entry["ok"] = False
            entry["error"] = f"{type(error).__name__}: {error}"
        entry["ms"] = round((clock() - t0) * 1000, 2)
        executed += 1
        succeeded += 1 if entry["ok"] else 0
        if keep != "errors" or not entry["ok"]:
            results.append(entry)
        if not entry["ok"]:
            if failed_at is None:
                failed_at = i
            if stop_on_error:
                break
        if (
            budget_ms is not None
            and i + 1 < len(calls)
            and (clock() - started) * 1000 >= budget_ms
        ):
            carry = _carry(calls, i + 1, values)
            if carry is not None:  # a non-JSON value is still referenced: keep going
                next_index = i + 1
                break
    out = {
        "status": "partial"
        if next_index is not None
        else "failed"
        if failed_at is not None
        else "ok",
        "total": len(calls),
        "start": start,
        "executed": executed,
        "succeeded": succeeded,
        "failed_at": failed_at,
        "results": results,
        "elapsed_ms": round((clock() - started) * 1000, 1),
        "native_started": attempted,
    }
    if next_index is not None:
        out["next_index"] = next_index
        out["carry"] = {key: serialize(value) for key, value in carry.items()}
    return out
