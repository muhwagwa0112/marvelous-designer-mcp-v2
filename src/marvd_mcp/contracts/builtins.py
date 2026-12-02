"""Explicit, bounded adapter rules; never infer execution authority from API names.

The caller selects this table from trusted adapter configuration with a review ID
and observed runtime fingerprint. No bindings are installed at module import.
These rules do not provide approval to mutate or claim MD fixture verification.
"""

from __future__ import annotations

from dataclasses import replace

from ..docs_api import parse_signature
from .model import ApprovedBinding, ArgumentValidator, PathSpec
from .registry import signature_key

# Exact official signatures, including parameter names, are intentionally pinned.
# A changed signature requires a reviewed table change, not a heuristic match.
_RULES = (
    (
        "fabric_api",
        "GetFabricIndexForPattern (patternIndex: int) -> int",
        {"scene_read"},
        "GetterValue",
        (),
        ("target_resolved",),
        (),
        (ArgumentValidator("patternIndex", minimum=0),),
    ),
    ("pattern_api", "GetPatternCount () -> int", {"scene_read"}, "GetterValue", (), (), (), ()),
    (
        "pattern_api",
        "GetPatternPieceName (_patternIndex: int) -> str",
        {"scene_read"},
        "GetterValue",
        (),
        (),
        (),
        (ArgumentValidator("_patternIndex", minimum=0),),
    ),
    (
        "pattern_api",
        "SetPatternPieceName (_patternIndex: int, _patternName: str) -> None",
        {"scene_read", "scene_write"},
        "VoidReadback",
        (),
        ("target_resolved",),
        ("pattern_name_matches",),
        (ArgumentValidator("_patternIndex", minimum=0),),
    ),
    (
        "fabric_api",
        "AssignFabricToPattern (_fabricIndex: int, _patternIndex: int, _assignOption: int) -> bool",
        {"scene_read", "scene_write"},
        "BooleanSuccess",
        (),
        ("target_resolved", "colorway_scope_resolved"),
        ("fabric_assignment_matches_scope",),
        (
            ArgumentValidator("_fabricIndex", minimum=0),
            ArgumentValidator("_patternIndex", minimum=0),
        ),
    ),
    (
        "export_api",
        "ExportZPrjW (_filePath: str, _bCreateThumbnail: bool) -> str",
        {"scene_read", "scene_write", "file_write"},
        "NonEmptyPath",
        (PathSpec("_filePath", "output"),),
        ("fresh_output_approved",),
        ("fresh_project_artifact", "active_document_observed"),
        (),
    ),
    (
        "import_api",
        "ImportZprjW (filePath: str, loadOption: ImportZPRJOption) -> bool",
        {"scene_read", "scene_write", "destructive"},
        "BooleanSuccess",
        (PathSpec("filePath", "input"),),
        ("project_load_semantics_explicit", "checkpoint_valid", "import_zprj_codec_registered"),
        ("target_project_loaded", "load_scope_matches"),
        (),
    ),
    (
        "utility_api",
        "NewProject () -> None",
        {"scene_read", "scene_write", "destructive"},
        "VoidReadback",
        (),
        ("project_new_semantics_explicit", "checkpoint_valid"),
        ("new_project_observed",),
        (),
    ),
    (
        "export_api",
        "ExportOBJW (_filePath: str, _options: ImportExportOption) -> list[str]",
        {"scene_read", "file_write"},
        "ArtifactSet",
        (PathSpec("_filePath", "output"),),
        ("export_options_validated", "fresh_output_approved"),
        ("artifact_bundle_complete",),
        (),
    ),
    (
        "export_api",
        "ExportFBXW (_filePath: str, _options: ImportExportOption) -> list[str]",
        {"scene_read", "file_write"},
        "ArtifactSet",
        (PathSpec("_filePath", "output"),),
        ("export_options_validated", "fresh_output_approved"),
        ("artifact_bundle_complete",),
        (),
    ),
    (
        "utility_api",
        "Simulate (_steps: int) -> bool",
        {"scene_read", "scene_write"},
        "BooleanSuccess",
        (),
        ("simulation_preconditions_observed",),
        ("simulation_scope_observed",),
        (ArgumentValidator("_steps", minimum=1),),
    ),
)

# Reviewed against the recovered MD2026.1.149.58486 / CPython 3.11 manifest.
# No positional heuristic: both sides of every accepted pair are pinned.
_NATIVE_SIGNATURES = {
    "api.fabric_api.GetFabricIndexForPattern": "GetFabricIndexForPattern(arg0: int) -> int",
    "api.pattern_api.GetPatternPieceName": "GetPatternPieceName(arg0: int) -> str",
    "api.pattern_api.SetPatternPieceName": "SetPatternPieceName(arg0: int, arg1: str) -> None",
    "api.fabric_api.AssignFabricToPattern": (
        "AssignFabricToPattern(arg0: int, arg1: int, arg2: int) -> bool"
    ),
    "api.export_api.ExportZPrjW": "ExportZPrjW(arg0: str, arg1: bool) -> str",
    "api.import_api.ImportZprjW": (
        "ImportZprjW(arg0: str, arg1: Marvelous::ImportZPRJOption) -> bool"
    ),
    "api.utility_api.Simulate": "Simulate(arg0: int) -> bool",
}
SIGNATURE_ADAPTER_ID = "md2026.1.149.58486-cpython311-positional-v1"
SIGNATURE_ADAPTER_SOURCE = "artifacts/host-fixtures/current-runtime-manifest.json"
PROJECT_IO_BUILD = "2026.1.263.59265"
_PROJECT_IO_ALIASES = frozenset(
    {
        "api.fabric_api.GetFabricIndexForPattern",
        "api.pattern_api.GetPatternPieceName",
        "api.export_api.ExportZPrjW",
        "api.import_api.ImportZprjW",
        "api.utility_api.Simulate",
    }
)

# These pairs qualify the already-installed animation roles, not additional
# default builtin bindings. Observed on MD 2026.1.149.58486 / CPython 3.11.
_ANIMATION_SIGNATURE_PAIRS = {
    **{
        'api.utility_api.' + name: (
            name + '(_frame: double) -> None',
            name + '(arg0: float) -> None',
        )
        for name in (
            'SetStartAnimationFrame',
            'SetEndAnimationFrame',
            'SetCurrentAnimationFrame',
            'MoveAnimationFrame',
        )
    },
    'api.utility_api.SetAnimationRecording': (
        'SetAnimationRecording(_bStart: bool) -> None',
        'SetAnimationRecording(arg0: bool) -> None',
    ),
    'api.utility_api.RunAnimationRecording': (
        'RunAnimationRecording(_startFrame: double, _endFrame: double) -> None',
        'RunAnimationRecording(arg0: float, arg1: float) -> None',
    ),
}


def reviewed_signature_adapter(
    capability_id: str, documented: str, runtime: str, *, md_build="2026.1.149.58486"
) -> dict | None:
    """Look up code-owned approval; wire dictionaries cannot extend this table."""
    if md_build != "2026.1.149.58486" and (
        md_build != PROJECT_IO_BUILD or capability_id not in _PROJECT_IO_ALIASES
    ):
        return None
    animation = _ANIMATION_SIGNATURE_PAIRS.get(capability_id)
    native = animation[1] if animation else _NATIVE_SIGNATURES.get(capability_id)
    if native is None or signature_key(parse_signature(runtime)) != signature_key(
        parse_signature(native)
    ):
        return None
    candidates = [('utility_api', animation[0])] if animation else [(m, s) for m, s, *_ in _RULES]
    for module, raw in candidates:
        expected = parse_signature(raw)
        if capability_id == f"api.{module}.{expected.name}" and signature_key(
            parse_signature(documented)
        ) == signature_key(expected):
            observed = parse_signature(runtime)
            return {
                "id": f"md{md_build}-cpython311-positional-v1",
                "argument_aliases": tuple(
                    (a.name, b.name)
                    for a, b in zip(expected.parameters, observed.parameters, strict=False)
                ),
                "type_aliases": tuple(
                    (a.type.name, b.type.name)
                    for a, b in zip(expected.parameters, observed.parameters, strict=False)
                    if a.type.name != b.type.name
                ),
                "source": (
                    "MD .263 signed runtime manifest, request 4f695d04-2657-4b2b-9b83-559a9825ffa9"
                    if md_build == PROJECT_IO_BUILD
                    else 'MD 2026.1.149.58486 native observation; '
                    'https://developer.marvelousdesigner.com/list.html'
                    if animation
                    else SIGNATURE_ADAPTER_SOURCE
                ),
            }
    return None


def reviewed_builtin_bindings(
    manifest: dict, *, runtime_fingerprint: str, approval_id: str, runtime: dict | None = None
) -> dict[str, tuple[ApprovedBinding, ...]]:
    """Select exact documented signatures and optionally reviewed native pairs.

    Missing/mismatched signatures produce no binding; native options still require
    registered field codecs. Runtime pairs require the reviewed build/ABI and
    current fingerprint. No presence, constructors, or evidence are fabricated.
    """
    result = {}
    for module, raw, effects, rule, paths, preconditions, postconditions, validators in _RULES:
        expected = parse_signature(raw)
        entries = manifest.get("modules", {}).get(module, {}).get("functions", [])
        matches = [
            signature
            for entry in entries
            if entry["name"] == expected.name
            for signature in entry.get("signatures", [])
            if signature_key(parse_signature(signature)) == signature_key(expected)
        ]
        if not matches:
            continue
        option_codecs = tuple(
            p.type.name
            for p in expected.parameters
            if p.type.name in {"ImportZPRJOption", "ImportExportOption"}
        )
        result[f"api.{module}.{expected.name}"] = (
            ApprovedBinding(
                signature=matches[0],
                effects=frozenset(effects),
                return_rule=rule,
                approval_id=approval_id,
                runtime_fingerprint=runtime_fingerprint,
                path_specs=paths,
                preconditions=preconditions,
                required_postconditions=postconditions,
                validators=validators,
                option_codecs=option_codecs,
                modal_behavior="none",
                thread_affinity="md_main",
                retry_policy="never",
                source_ids=("D02",),
            ),
        )
    if runtime is not None:
        from .registry import runtime_fingerprint as fingerprint_of

        if (
            runtime.get("md_build") not in {"2026.1.149.58486", PROJECT_IO_BUILD}
            or runtime.get("python_abi") != "cpython-311"
            or fingerprint_of(runtime) != runtime_fingerprint
        ):
            return result
        for capability, bindings in list(result.items()):
            original = bindings[0]
            _, module, function = capability.split(".", 2)
            entries = runtime.get("modules", {}).get(module, {}).get("functions", [])
            signatures = [
                raw
                for entry in entries
                if entry.get("name") == function
                for raw in entry.get("signatures", [])
            ]
            if len(signatures) != 1:
                continue
            adapter = reviewed_signature_adapter(
                capability, original.signature, signatures[0], md_build=runtime["md_build"]
            )
            if adapter is None:
                continue
            aliases = dict(adapter["argument_aliases"])
            result[capability] = (
                replace(
                    original,
                    signature=signatures[0],
                    documented_signature=original.signature,
                    signature_adapter_id=adapter["id"],
                    argument_aliases=adapter["argument_aliases"],
                    type_aliases=adapter["type_aliases"],
                    path_specs=tuple(
                        replace(p, argument=aliases[p.argument]) for p in original.path_specs
                    ),
                    validators=tuple(
                        replace(v, argument=aliases[v.argument]) for v in original.validators
                    ),
                    source_ids=original.source_ids + (adapter["source"],),
                ),
            )
    return result
