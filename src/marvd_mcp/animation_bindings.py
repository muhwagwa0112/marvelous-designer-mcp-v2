"""Animation frame/recording bindings for the WP13 host probe.

The runtime advertises frame getters, frame setters, an animation-layer frame range and
two recording entry points, but no getter for a recording flag or for a frame rate. So the
probe binds exactly what the runtime states, uses the same-call frame readback the plugin
already implements for the setters, and observes the raw return of the recording calls
without inventing a status property. A production animation profile stays unavailable until
those measurements exist.
"""

from __future__ import annotations

from .contracts import runtime_fingerprint
from .shared.codec import digest

ANIMATION_PROFILE_PREFIX = "animation"
MAX_LAYER_INDEX = 15
MAX_FRAME = 100_000
# The plugin turns a documented -FLT_MAX invalid-value sentinel into a tagged observation
# instead of letting a completed read fail JSON encoding (and quarantine the writer).
FRAME_VALUE_NORMALIZER = "animation_frame_getter_value"

GETTERS = (
    ("GetStartAnimationFrame", "GetStartAnimationFrame() -> float"),
    ("GetEndAnimationFrame", "GetEndAnimationFrame() -> float"),
    ("GetTotalEndAnimationFrame", "GetTotalEndAnimationFrame() -> float"),
    ("GetCurrentAnimationFrame", "GetCurrentAnimationFrame() -> float"),
)
LAYER_RANGE = (
    "GetAnimationLayerFrameRange",
    "GetAnimationLayerFrameRange(arg0: int) -> Tuple[float, float]",
)
FRAME_SETTERS = (
    ("SetStartAnimationFrame", "SetStartAnimationFrame(arg0: float) -> None"),
    ("SetEndAnimationFrame", "SetEndAnimationFrame(arg0: float) -> None"),
    ("SetCurrentAnimationFrame", "SetCurrentAnimationFrame(arg0: float) -> None"),
    ("MoveAnimationFrame", "MoveAnimationFrame(arg0: float) -> None"),
)
RECORDING_CALLS = (
    ("SetAnimationRecording", "SetAnimationRecording(arg0: bool) -> None"),
    ("RunAnimationRecording", "RunAnimationRecording(arg0: float, arg1: float) -> None"),
)
CLOTH_POSITIONS = ("GetClothPositions", "GetClothPositions(arg0: List[float]) -> None")


def _signatures(runtime: dict, module: str, function: str) -> list[str]:
    entry = next(
        (
            item
            for item in runtime["modules"].get(module, {}).get("functions", [])
            if item["name"] == function
        ),
        None,
    )
    if entry is None:
        raise ValueError("ANIMATION_RUNTIME_ENTRY_MISSING:" + function)
    return list(entry.get("signatures") or [])


def animation_bindings(runtime: dict, *, profile_id: str) -> dict:
    """Bind the frame/recording capabilities for animation profiles only."""
    if not profile_id.startswith(ANIMATION_PROFILE_PREFIX):
        return {}
    fingerprint = runtime_fingerprint(runtime)
    if fingerprint is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    bindings = {}

    def add(
        capability,
        signature,
        *,
        effects,
        return_rule,
        preconditions,
        postconditions,
        validators,
        scope,
        value_normalizer=None,
    ):
        if signature not in _signatures(runtime, "utility_api", capability.rsplit(".", 1)[-1]):
            raise ValueError("ANIMATION_RUNTIME_SIGNATURE_UNRESOLVED:" + signature)
        binding = {
            "profile_id": profile_id,
            "kind": "api",
            "module": "utility_api",
            "function": capability.rsplit(".", 1)[-1],
            "workflow": None,
            "signature": signature,
            "effects": list(effects),
            "paths": [],
            "return_rule": return_rule,
            "runtime_fingerprint": fingerprint,
            "preconditions": list(preconditions),
            "required_postconditions": list(postconditions),
            "validators": list(validators),
            "scope": scope,
            "source": (
                "bundled official_api_manifest.json utility_api frame/recording "
                "functions plus the observed runtime manifest"
            ),
        }
        if value_normalizer is not None:
            binding["value_normalizer"] = value_normalizer
        binding["contract_sha256"] = digest(binding)
        bindings[capability] = binding

    for function, signature in GETTERS:
        add(
            "api.utility_api." + function,
            signature,
            effects=("scene_read",),
            return_rule="GetterValue",
            preconditions=(),
            postconditions=(),
            validators=(),
            scope=(
                "raw animation frame observation; no recording state, frame rate or cache "
                "semantics are inferred"
            ),
            value_normalizer=FRAME_VALUE_NORMALIZER,
        )
    function, signature = LAYER_RANGE
    add(
        "api.utility_api." + function,
        signature,
        effects=("scene_read",),
        return_rule="GetterValue",
        preconditions=(),
        postconditions=(),
        validators=({"argument": "arg0", "minimum": 0, "maximum": MAX_LAYER_INDEX},),
        scope=(
            "raw animation-layer frame range; the documented -FLT_MAX sentinel for an absent "
            "layer is reported as observed, never interpreted as a recording flag"
        ),
        value_normalizer=FRAME_VALUE_NORMALIZER,
    )
    for function, signature in FRAME_SETTERS:
        add(
            "api.utility_api." + function,
            signature,
            effects=("scene_write",),
            return_rule="GetterValue",
            preconditions=("owned_fixture_checkpoint",),
            postconditions=("animation_frame_matches",),
            validators=({"argument": "arg0", "minimum": 0, "maximum": MAX_FRAME},),
            scope=(
                "frame setter probe: the same-call getter readback proves the frame value "
                "only; no timeline, cache or recording effect is claimed"
            ),
        )
    function, signature = RECORDING_CALLS[0]
    add(
        "api.utility_api." + function,
        signature,
        effects=("scene_write",),
        return_rule="GetterValue",
        preconditions=("owned_fixture_checkpoint",),
        postconditions=(),
        validators=(),
        scope=(
            "recording entry point probe: the documented return is void, so the raw return is "
            "observed and the frame/layer getters are re-read afterwards; whether an armed "
            "recording is observable at all is exactly what the probe measures"
        ),
    )
    function, signature = CLOTH_POSITIONS
    add(
        "api.utility_api." + function,
        signature,
        effects=("scene_read",),
        return_rule="GetterValue",
        preconditions=(),
        postconditions=("cloth_positions_sampled",),
        validators=(),
        scope=(
            "host cloth-vertex readback: the documented output list is re-read through the same "
            "module so bounded full before/after XYZ, count/digest/head and read stability become "
            "evidence; "
            "native array order is not temporal identity and absolute units/topology are "
            "unverified; the operation still returns None "
            "and nothing about frames, time or cache content is claimed"
        ),
    )
    function, signature = RECORDING_CALLS[1]
    add(
        "api.utility_api." + function,
        signature,
        effects=("scene_write",),
        return_rule="GetterValue",
        preconditions=("owned_fixture_checkpoint",),
        postconditions=("animation_layer_recorded",),
        validators=(
            {"argument": "arg0", "minimum": 0, "maximum": MAX_FRAME},
            {"argument": "arg1", "minimum": 0, "maximum": MAX_FRAME},
        ),
        scope=(
            "bounded recording probe: the frame range is validated before dispatch and the "
            "animation layer range is re-read in the same call, so a layer covering the "
            "requested span proves the recorded effect; resume, sample continuity and cache "
            "content stay unclaimed"
        ),
    )
    return bindings
