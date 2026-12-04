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

import math
import time
from dataclasses import dataclass

from .codec import canonical_bytes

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
        if "$ref" in value:
            _validate_ref(value)
            ref = value["$ref"]
            if ref not in values:
                raise KeyError("unresolved $ref " + ref)
            out = values[ref]
            if "key" in value:
                key = value["key"]
                if isinstance(out, (list, tuple)):
                    if type(key) is not int or not 0 <= key < len(out):
                        raise ValueError("$ref list key must index its returned value")
                elif isinstance(out, dict):
                    if type(key) is not str or key not in out:
                        raise ValueError("$ref dict key must name a returned field")
                else:
                    raise ValueError("$ref key requires a returned list or object")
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
        if "$ref" in value:
            _validate_ref(value)
            found.add(value["$ref"])
        else:
            for item in value.values():
                refs_in(item, found)
    return found


def _plain(value, depth=0):
    if depth > 20:
        return False
    if type(value) is float:
        return math.isfinite(value)
    if value is None or type(value) in (bool, int, str):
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


def _validate_ref(value):
    if set(value) - {"$ref", "key"}:
        raise ValueError("$ref cannot be mixed with ordinary object fields")
    if type(value["$ref"]) is not str or not value["$ref"].strip():
        raise ValueError("$ref must name a non-empty call id")
    if "key" in value and type(value["key"]) not in (int, str):
        raise ValueError("$ref key must be an integer index or string field")
    if type(value.get("key")) is int and value["key"] < 0:
        raise ValueError("$ref index must be non-negative")


def _validate_expect(expect):
    canonical_bytes(expect)
    if not isinstance(expect, dict):
        return
    if not expect or set(expect) - {"type", "min", "not", "equals"}:
        raise ValueError("expect must contain known, non-empty conditions")
    if "equals" in expect and set(expect) != {"equals"}:
        raise ValueError("equals must be the only expectation condition")
    if "type" in expect and (type(expect["type"]) is not str or expect["type"] not in _TYPES):
        raise ValueError("unknown expect type " + str(expect["type"]))
    if "min" in expect:
        if not _finite_number(expect["min"]):
            raise ValueError("expect min must be a finite number")
        if "type" in expect and expect["type"] not in ("int", "float"):
            raise ValueError("expect min requires a numeric type")


def _finite_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _equal(left, right):
    # Python equates True and 1; the batch JSON contract deliberately does not.
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _equal(a, b) for a, b in zip(left, right, strict=False)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(left[k], right[k]) for k in left)
    return left == right


def _check(expect, value):
    _validate_expect(expect)
    if not isinstance(expect, dict):
        return _equal(value, expect)
    if "equals" in expect:
        return _equal(value, expect["equals"])
    if "not" in expect and _equal(value, expect["not"]):
        return False
    if "type" in expect:
        if not isinstance(value, _TYPES[expect["type"]]):
            return False
        if expect["type"] in ("int", "float") and isinstance(value, bool):
            return False
        if isinstance(value, float) and not math.isfinite(value):
            return False
    return not ("min" in expect and (not _finite_number(value) or value < expect["min"]))


@dataclass(frozen=True)
class CompiledBatch:
    calls: tuple
    return_contracts: tuple


def compile_batch(calls, return_contracts=None):
    """Validate the whole graph before native entry; contracts come from trusted code."""
    canonical_bytes(calls)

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
        cid = call.get("id", str(i))
        if type(cid) is not str or not cid.strip():
            raise ValueError(f"call {i}: id must be a non-empty string")
        if cid in seen:
            raise ValueError("duplicate call id " + cid)
        if not isinstance(call.get("args", []), list) or not isinstance(
            call.get("kwargs", {}), dict
        ):
            raise ValueError(f"call {i}: args must be a list and kwargs an object")
        for field in ("module", "function"):
            if type(call.get(field)) is not str or not call[field].isidentifier():
                raise ValueError(f"call {i}: {field} must be an identifier")
        if "expect" in call:
            _validate_expect(call["expect"])
        refs = refs_in(call.get("args", [])) | refs_in(call.get("kwargs", {}))
        missing = refs - seen
        if missing:
            raise ValueError(f"call {i}: $ref must name an earlier call: {sorted(missing)}")
        seen.add(cid)
    contracts = return_contracts or {}
    if not isinstance(contracts, dict) or set(contracts) - seen:
        raise ValueError("return_contracts must map known call ids to trusted rules")

    def check_known_shape(value):
        if isinstance(value, list):
            for child in value:
                check_known_shape(child)
        elif isinstance(value, dict):
            if "$ref" in value and "key" in value:
                rule = contracts.get(value["$ref"])
                if rule in {
                    "BooleanSuccess",
                    "NonNegativeIndex",
                    "NonEmptyPath",
                    "ZeroSuccess",
                    "VoidReadback",
                }:
                    raise ValueError("$ref key cannot index a known scalar return")
                if rule == "ArtifactSet" and type(value["key"]) is not int:
                    raise ValueError("$ref key must index the known artifact list")
            else:
                for child in value.values():
                    check_known_shape(child)

    for call in calls:
        check_known_shape(call.get("args", []))
        check_known_shape(call.get("kwargs", {}))
    # Snapshot the plan so subsequent client mutations do not alter this compilation.
    import json

    snapshot = json.loads(canonical_bytes(calls))
    return CompiledBatch(tuple(snapshot), tuple(contracts.items()))


def validate(calls):
    compile_batch(calls)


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


def execute(
    kwargs,
    invoke,
    serialize,
    clock=time.monotonic,
    *,
    return_contracts=None,
    evaluate_return=None,
    verify_return=None,
    prepare_return=None,
):
    """invoke(operation) runs one native call; serialize(value) makes it JSON-safe."""
    compiled = compile_batch(kwargs.get("calls"), return_contracts)
    calls = compiled.calls
    contracts = dict(compiled.return_contracts)
    if contracts and not callable(evaluate_return):
        raise ValueError("trusted return contracts require a return evaluator")
    stop_on_error = kwargs.get("stop_on_error", True) is not False
    keep = kwargs.get("return_values", "all")
    if keep not in ("all", "refs", "errors"):
        raise ValueError("return_values must be all, refs or errors")
    start = kwargs.get("start", 0)
    if type(start) is not int or not 0 <= start < len(calls):
        raise ValueError("start must index a call of this batch")
    budget_ms = kwargs.get("budget_ms")
    if budget_ms is not None and (
        type(budget_ms) not in (int, float) or not 50 <= budget_ms <= 600000
    ):
        raise ValueError("budget_ms must be 50..600000")
    seed = kwargs.get("seed", {})
    if not isinstance(seed, dict):
        raise ValueError("seed must be an object")
    canonical_bytes(seed)
    prefix = {call.get("id", str(i)) for i, call in enumerate(calls[:start])}
    if set(seed) - prefix:
        raise ValueError("seed may contain only completed prefix call ids")
    needed = set()
    for call in calls[start:]:
        refs_in(call.get("args", []), needed)
        refs_in(call.get("kwargs", {}), needed)
    if (needed & prefix) - set(seed):
        raise ValueError("seed is missing a referenced completed prefix value")
    started = clock()
    values, results = dict(seed), []
    failed_at = None
    succeeded = 0
    attempted = False
    executed = 0
    next_index, carry = None, None
    reason_code = None
    unknown_return = False
    for i in range(start, len(calls)):
        call = calls[i]
        cid = str(call.get("id", i))
        entry = {"id": cid, "function": call.get("module", "") + "." + call.get("function", "")}
        t0 = clock()
        invoking = False
        try:
            args = _resolve(call.get("args", []), values)
            kw = _resolve(call.get("kwargs", {}), values)
            hazard = _hazard(call.get("module"), call.get("function"), args)
            if hazard:
                raise ValueError(hazard)
            op = {
                "module": call.get("module"),
                "function": call.get("function"),
                "args": args,
                "kwargs": kw,
            }
            prepared_post = None
            if prepare_return is not None and cid in contracts:
                prepared_post = prepare_return(op, contracts[cid])
            invoking = True
            value = invoke(op)
            attempted = True
            invoking = False
            values[cid] = value
            ok = True if "expect" not in call else _check(call["expect"], value)
            if cid in contracts:
                evaluation = evaluate_return(value, contracts[cid])
                outcome = (
                    evaluation.get("api_outcome")
                    if isinstance(evaluation, dict)
                    else evaluation.api_outcome
                )
                code = (
                    evaluation.get("reason_code")
                    if isinstance(evaluation, dict)
                    else evaluation.reason_code
                )
                if (
                    outcome == "unknown"
                    and code == "READBACK_REQUIRED"
                    and (prepared_post is not None or verify_return)
                ):
                    try:
                        if prepared_post is not None:
                            post = prepared_post(value)
                        else:
                            post = verify_return(op, value, contracts[cid])
                    except Exception as error:
                        post = {"state": "unavailable", "error": str(error)}
                    entry["postcondition"] = post
                    if post.get("state") == "passed":
                        outcome, code = "success", None
                entry["api_outcome"] = outcome
                if outcome != "success":
                    ok = False
                    entry["reason_code"] = code or "RETURN_CONTRACT_UNCONFIRMED"
                    entry["error"] = entry["reason_code"]
                    unknown_return = unknown_return or outcome == "unknown"
            entry["ok"] = ok
            if keep == "all" or (keep == "refs" and "id" in call) or not ok:
                entry["value"] = serialize(value)
            if not ok:
                entry.setdefault("error", f"expectation failed: {call.get('expect')!r}")
        except Exception as error:  # noqa: BLE001 - reported per call
            msg = str(error)
            pybind_arg_reject = (
                isinstance(error, (TypeError, ValueError))
                and "incompatible function arguments." in msg
                and "The following argument types are supported:" in msg
            )
            if invoking:
                entered = False if pybind_arg_reject else getattr(error, "native_started", True)
                attempted = attempted or entered
                if entered:
                    unknown_return = True
            entry["ok"] = False
            entry["native_started"] = (
                False
                if (invoking and pybind_arg_reject)
                else getattr(error, "native_started", invoking)
            )
            entry["error"] = f"{type(error).__name__}: {error}"
        entry["ms"] = round((clock() - t0) * 1000, 2)
        executed += 1
        succeeded += 1 if entry["ok"] else 0
        if keep != "errors" or not entry["ok"]:
            results.append(entry)
        if not entry["ok"]:
            if failed_at is None:
                failed_at = i
            if stop_on_error or unknown_return:
                break
        if budget_ms is not None and i + 1 < len(calls) and (clock() - started) * 1000 >= budget_ms:
            carry = _carry(calls, i + 1, values)
            if carry is not None:
                carry = {key: serialize(value) for key, value in carry.items()}
                try:
                    canonical_bytes(carry)
                except ValueError:
                    carry = None
                else:
                    next_index = i + 1
                    break
            # An opaque value cannot cross the JSON boundary. Do not turn a bounded
            # slice into an unbounded run; a compiler must group a known atomic route.
            reason_code = "OPAQUE_CONTINUATION_UNSUPPORTED"
            if failed_at is None:
                failed_at = i
            break
    out = {
        "status": "unknown_outcome"
        if unknown_return
        else "partial"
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
    if reason_code:
        out["reason_code"] = reason_code
    if unknown_return:
        out["effect_state"] = "unknown"
        out["postcondition_state"] = "not_checked"
    elif contracts and len(contracts) == len(calls):
        out["effect_state"] = (
            "applied" if attempted and failed_at is None else "partial" if attempted else "none"
        )
        out["postcondition_state"] = "passed" if failed_at is None else "failed"
    if next_index is not None:
        out["next_index"] = next_index
        out["carry"] = carry
    return out
