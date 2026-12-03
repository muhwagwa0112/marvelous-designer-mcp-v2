"""Reviewed call bindings and measured geometry for bounded simulation/recording."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..contracts import runtime_fingerprint, signature_key, validate_type
from ..contracts.builtins import reviewed_signature_adapter
from ..contracts.model import ArgumentValidator
from ..docs_api import parse_signature
from ..presets.simulation_profiles import SimulationError
from ..shared.codec import NativeCodec, canonical_bytes, loads


class NativeBindingMap:
    """Trusted role map over documented AND observed reviewed native bindings.

    roles['simulate'] = {'capability_id': 'api.utility_api.Simulate',
                         'parameters': {'steps': '_steps'}, 'constants': {}}.
    Recording start/stop can map to the SAME observed capability with different
    reviewed boolean constants. No role implies a fabricated native function.
    """

    def __init__(
        self, official_manifest: dict, runtime_manifest: dict, bindings: dict, roles: dict
    ):
        self.runtime_fingerprint = runtime_fingerprint(runtime_manifest)
        if self.runtime_fingerprint is None:
            raise SimulationError("RUNTIME_FINGERPRINT_UNRESOLVED")
        self.bindings = loads(canonical_bytes(bindings))
        self.roles = loads(canonical_bytes(roles))
        self._signatures = {}
        from ..current_recording_profile import measured_recording_roles

        recording_pairs = measured_recording_roles(runtime_manifest, self.bindings)
        for role, mapping in self.roles.items():
            if set(mapping) != {"capability_id", "parameters", "constants"}:
                raise SimulationError("ROLE_BINDING_INVALID")
            binding = self.bindings.get(mapping["capability_id"])
            if (
                not binding
                or binding.get("kind") != "api"
                or binding.get("runtime_fingerprint") != self.runtime_fingerprint
            ):
                raise SimulationError("NATIVE_BINDING_UNRESOLVED")
            signature = parse_signature(binding.get("signature", ""))
            if signature.status != "parsed" or signature.name != binding["function"]:
                raise SimulationError("SIGNATURE_UNRESOLVED")
            adapted_signature = False
            for manifest in (official_manifest, runtime_manifest):
                functions = (
                    manifest.get("modules", {}).get(binding["module"], {}).get("functions", [])
                )
                signatures = [
                    raw
                    for item in functions
                    if item.get("name") == binding["function"]
                    for raw in item.get("signatures", [])
                ]
                if manifest is runtime_manifest and adapted_signature and len(signatures) != 1:
                    raise SimulationError("OFFICIAL_RUNTIME_SIGNATURE_MISMATCH")
                if not any(
                    signature_key(parse_signature(raw)) == signature_key(signature)
                    for raw in signatures
                ):
                    pair = recording_pairs.get(mapping["capability_id"])
                    if (
                        manifest is official_manifest
                        and pair
                        and len(signatures) == 1
                        and signature_key(parse_signature(signatures[0]))
                        == signature_key(parse_signature(pair[0]))
                        and signature_key(signature) == signature_key(parse_signature(pair[1]))
                    ):
                        adapted_signature = True
                        continue
                    if (
                        manifest is official_manifest
                        and mapping["capability_id"] == "api.utility_api.SetSimulationQuality"
                        and binding.get("simulation_build_qualification")
                        and len(signatures) == 1
                        and runtime_manifest.get("python_abi") == "cpython-311"
                        and signature_key(parse_signature(signatures[0]))
                        == signature_key(
                            parse_signature(
                                "SetSimulationQuality(_quality: int, _simulationMode: int) -> None"
                            )
                        )
                        and signature_key(signature)
                        == signature_key(
                            parse_signature("SetSimulationQuality(arg0: int, arg1: int) -> None")
                        )
                    ):
                        from ..simulation_quality import MEASURED_BUILD, measured_cpu_control

                        if (
                            runtime_manifest.get("md_build") == MEASURED_BUILD
                            and binding["simulation_build_qualification"]
                            == measured_cpu_control(runtime_manifest)["binding"]
                        ):
                            adapted_signature = True
                            continue
                    # Approval comes from the code-owned pair table, never binding
                    # dictionary fields supplied by a caller. Runtime stays exact.
                    if not (
                        manifest is official_manifest
                        and len(signatures) == 1
                        and runtime_manifest.get("python_abi") == "cpython-311"
                        and (
                            runtime_manifest.get("md_build") == "2026.1.149.58486"
                            or (
                                mapping["capability_id"] == "api.utility_api.Simulate"
                                and binding.get("simulation_build_qualification")
                            )
                        )
                        and reviewed_signature_adapter(
                            mapping["capability_id"],
                            signatures[0],
                            signature.raw,
                            md_build=runtime_manifest.get("md_build"),
                        )
                    ):
                        raise SimulationError("OFFICIAL_RUNTIME_SIGNATURE_MISMATCH")
                    adapted_signature = True
            parameters = mapping["parameters"]
            constants = mapping["constants"]
            if type(parameters) is not dict or type(constants) is not dict:
                raise SimulationError("ROLE_PARAMETERS_INVALID")
            names = {parameter.name for parameter in signature.parameters}
            mapped = list(parameters.values())
            if (
                any(type(value) is not str for value in mapped)
                or len(set(mapped)) != len(mapped)
                or set(mapped) & set(constants)
                or (set(mapped) | set(constants)) - names
            ):
                raise SimulationError("ROLE_PARAMETERS_INVALID")
            self._signatures[role] = signature

    def require(self, *roles: str) -> None:
        if any(role not in self.roles for role in roles):
            raise SimulationError(
                "NATIVE_ROLE_UNRESOLVED:"
                + ",".join(role for role in roles if role not in self.roles)
            )

    def operation(self, role: str, values: dict | None = None) -> dict:
        self.require(role)
        mapping, values = self.roles[role], values or {}
        if set(values) != set(mapping["parameters"]):
            raise SimulationError("ROLE_ARGUMENTS_MISMATCH")
        binding = self.bindings[mapping["capability_id"]]
        signature = self._signatures[role]
        supplied = {
            **mapping["constants"],
            **{mapping["parameters"][key]: value for key, value in values.items()},
        }
        for parameter in signature.parameters:
            if parameter.name not in supplied:
                if parameter.default_raw is None:
                    raise SimulationError("NATIVE_ARGUMENT_REQUIRED")
                continue
            validate_type(
                supplied[parameter.name], parameter.type, tuple(binding.get("option_fields", {}))
            )
        for raw in binding.get("validators", []):
            validator = ArgumentValidator(**raw)
            if validator.argument in supplied:
                validator.validate(supplied[validator.argument])
        # Preserve positional-only calling conventions without inserting defaults.
        args, kwargs, skipped = [], {}, False
        for parameter in signature.parameters:
            if parameter.name not in supplied:
                skipped = True
            elif parameter.kind == "positional_only":
                if skipped:
                    raise SimulationError("POSITIONAL_DEFAULT_ADAPTER_REQUIRED")
                args.append(supplied[parameter.name])
            else:
                kwargs[parameter.name] = supplied[parameter.name]
        return {
            "kind": "api",
            "capability_id": mapping["capability_id"],
            "module": binding["module"],
            "function": binding["function"],
            "workflow": None,
            "args": args,
            "kwargs": kwargs,
        }

    def call(
        self,
        session: Any,
        role: str,
        values: dict | None,
        *,
        timeout: float,
        observed_preconditions: tuple[str, ...] = (),
    ) -> dict:
        return session.call(
            self.operation(role, values),
            timeout=timeout,
            observed_preconditions=observed_preconditions,
        )


def settled_result(result: dict) -> bool:
    return (
        result.get("transport_state") == "responded"
        and result.get("api_outcome") == "success"
        and result.get("postcondition_state") in {"passed", "not_applicable"}
        and result.get("effect_state") in {"none", "applied"}
    )


def uncertain_result(result: dict) -> bool:
    return (
        result.get("transport_state") == "uncertain"
        or result.get("api_outcome") == "unknown"
        or result.get("effect_state") == "unknown"
    )


def native_value(result: dict) -> Any:
    return NativeCodec().decode(result["result"])


def completed_step_count(result: dict, requested: int) -> int | None:
    """Only the plugin's same-request completion-contract observation counts work."""
    if not settled_result(result):
        return None
    try:
        value = native_value(result)
        observation = value["postcondition"]
        count = observation["completed_steps"]
        if (
            value["native_return"] is not True
            or observation["adapter"] != "fixed_steps_completed"
            or observation["observation_level"] != "native_completion_contract"
            or type(count) is not int
            or count != requested
        ):
            return None
        return count
    except (KeyError, TypeError, ValueError):
        return None


def simulation_role_binding(bindings: dict, *, max_call_steps: int) -> dict:
    """Extend a reviewed Simulate binding; does not discover/approve it from a name."""
    from ..presets.simulation_profiles import positive_integer
    from ..shared.codec import digest

    positive_integer(max_call_steps)
    capability = "api.utility_api.Simulate"
    original = bindings.get(capability)
    if not original or not original.get("runtime_fingerprint") or not original.get("signature"):
        raise SimulationError("SIMULATE_REVIEWED_BINDING_REQUIRED")
    selected = loads(canonical_bytes(original))
    if selected.get("return_rule") != "BooleanSuccess" or (
        selected.get("module"),
        selected.get("function"),
    ) != ("utility_api", "Simulate"):
        raise SimulationError("SIMULATE_BINDING_MISMATCH")
    selected.update(postcondition_adapter="fixed_steps_completed", max_call_steps=max_call_steps)
    # Scope the adapter extension itself into a NEW installation contract digest.
    selected["contract_sha256"] = digest(
        {key: value for key, value in selected.items() if key != "contract_sha256"}
    )
    return selected


@dataclass(frozen=True)
class GeometryObservation:
    """Construct only in the trusted geometry adapter; source is the owning session."""

    source: object
    request_id: str
    sample_id: str
    topology_sha256: str
    vertices: tuple[tuple[float, float, float], ...]
    meters_per_unit: float
    collisions_clear: bool | None
    evidence_id: str


def observe_settling(
    before: GeometryObservation | None,
    after: GeometryObservation | None,
    *,
    source: object,
    request_id: str,
    metric: str,
    threshold_m: float,
) -> dict:
    unknown = {"settled": None, "state": "not_observed", "metric": metric, "value_m": None}
    if before is None or after is None:
        return unknown
    if (
        before.source is not source
        or after.source is not source
        or after.request_id != request_id
        or before.sample_id == after.sample_id
        or not before.evidence_id
        or not after.evidence_id
        or not before.topology_sha256
        or before.topology_sha256 != after.topology_sha256
        or len(before.vertices) != len(after.vertices)
        or not after.vertices
    ):
        return {**unknown, "state": "geometry_unusable"}
    if len(after.vertices) > 1_000_000:
        raise SimulationError("GEOMETRY_OBSERVATION_TOO_LARGE")
    for scale in (before.meters_per_unit, after.meters_per_unit):
        if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
            raise SimulationError("GEOMETRY_UNIT_INVALID")
    distances = []
    for left, right in zip(before.vertices, after.vertices, strict=False):
        if (
            len(left) != 3
            or len(right) != 3
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in (*left, *right))
        ):
            raise SimulationError("GEOMETRY_VERTEX_INVALID")
        distances.append(
            math.dist(
                [v * before.meters_per_unit for v in left],
                [v * after.meters_per_unit for v in right],
            )
        )
    if metric == "max_vertex_displacement_m":
        value = max(distances)
    elif metric == "rms_vertex_displacement_m":
        value = math.sqrt(math.fsum(value * value for value in distances) / len(distances))
    else:
        raise SimulationError("SETTLING_METRIC_REQUIRED")
    if not math.isfinite(value):
        raise SimulationError("GEOMETRY_METRIC_NONFINITE")
    if type(threshold_m) not in (int, float) or not math.isfinite(threshold_m) or threshold_m < 0:
        raise SimulationError("SETTLING_THRESHOLD_INVALID")
    settled = value <= threshold_m and after.collisions_clear is True
    if after.collisions_clear is None:
        settled = None
    return {
        "settled": settled,
        "state": "observed" if settled is not None else "collision_unobserved",
        "metric": metric,
        "value_m": value,
        "threshold_m": threshold_m,
        "sample_id": after.sample_id,
        "request_id": request_id,
        "evidence_id": after.evidence_id,
        "quality_scope": "displacement_per_chunk_and_observed_collisions",
    }
