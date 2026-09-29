"""Explicit SDK bindings for checkpoint-owned local F-A fixture preparation."""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .shared.codec import digest


def fixture_bindings(runtime: dict, *, profile_id: str) -> dict:
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    entries = (
        (
            "pattern_api",
            "CreatePatternWithPoints",
            "CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int",
            "NonNegativeIndex",
            ["scene_write"],
            "created_pattern_index_observed",
            [],
            "https://developer.marvelousdesigner.com/scenario.html#pattern",
        ),
        (
            "fabric_api",
            "AddFabric",
            "AddFabric(arg0: str) -> int",
            "NonNegativeIndex",
            ["scene_write"],
            "added_fabric_index_observed",
            [{"position": 0, "name": "arg0", "direction": "input"}],
            "https://developer.marvelousdesigner.com/list.html",
        ),
        (
            "fabric_api",
            "ReplaceFabric",
            "ReplaceFabric(arg0: int, arg1: str) -> bool",
            "BooleanSuccess",
            ["scene_write"],
            "fabric_material_properties_changed",
            [{"position": 1, "name": "arg1", "direction": "input"}],
            "https://developer.marvelousdesigner.com/list.html#fabric-api",
        ),
        (
            "pattern_api",
            "GetPatternInformation",
            "GetPatternInformation(arg0: int) -> str",
            "GetterValue",
            ["scene_read"],
            None,
            [],
            "https://developer.marvelousdesigner.com/list.html",
        ),
        (
            "pattern_api",
            "GetAllStitchProperty",
            "GetAllStitchProperty() -> str",
            "GetterValue",
            ["scene_read"],
            None,
            [],
            "https://developer.marvelousdesigner.com/list.html",
        ),
        (
            "fabric_api",
            "GetFabricInfo",
            "GetFabricInfo(arg0: int) -> str",
            "GetterValue",
            ["scene_read"],
            None,
            [],
            "https://developer.marvelousdesigner.com/list.html",
        ),
        (
            "fabric_api",
            "ExportZFabW",
            "ExportZFabW(arg0: str, arg1: int) -> str",
            "NonEmptyPath",
            ["scene_read", "file_write"],
            "artifact_presence",
            [{"position": 0, "name": "arg0", "direction": "output"}],
            "https://developer.marvelousdesigner.com/list.html#fabric-api",
        ),
        (
            "fabric_api",
            "SetFabricNameW",
            "SetFabricNameW(arg0: int, arg1: str) -> None",
            "VoidReadback",
            ["scene_write"],
            "fabric_name_matches",
            [],
            "https://developer.marvelousdesigner.com/list.html#fabric-api",
        ),
        (
            "export_api",
            "GetAvatarCount",
            "GetAvatarCount() -> int",
            "GetterValue",
            ["scene_read"],
            None,
            [],
            "https://developer.marvelousdesigner.com/list.html",
        ),
    )
    bindings = {}
    for module, name, signature, rule, effects, postcondition, paths, source in entries:
        observed = next(
            (
                f
                for f in runtime["modules"].get(module, {}).get("functions", [])
                if f["name"] == name
            ),
            None,
        )
        if not observed or observed.get("signatures") != [signature]:
            raise ValueError("FIXTURE_SIGNATURE_UNRESOLVED:" + name)
        capability = f"api.{module}.{name}"
        binding = {
            "profile_id": profile_id,
            "kind": "api",
            "module": module,
            "function": name,
            "workflow": None,
            "signature": signature,
            "return_rule": rule,
            "effects": effects,
            "paths": paths,
            "runtime_fingerprint": fingerprint,
            "preconditions": ["owned_fixture_checkpoint"]
            if name in {'CreatePatternWithPoints', 'AddFabric', 'ReplaceFabric'}
            else [],
            "required_postconditions": [postcondition] if postcondition else [],
            "source": source,
            "scope": "fixture preparation and native observation; not sewing qualification",
        }
        if name == 'CreatePatternWithPoints':
            binding['invalidates_topology'] = True
        if name == 'ReplaceFabric':
            binding['scope'] = (
                'same-call GetFabricInfo projected change with source hash, target/catalog '
                'and non-target properties guarded; declared input additionally requires exact '
                'projection/name; '
                'not full source material/texture equivalence'
            )
        binding["contract_sha256"] = digest(binding)
        bindings[capability] = binding
    return bindings
