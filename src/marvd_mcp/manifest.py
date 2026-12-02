from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from .atomic import atomic_write_json, read_json
from .config import (
    CAPABILITY_VERIFICATION_PATH,
    OFFICIAL_MANIFEST_PATH,
    RUNTIME_MANIFEST_PATH,
    RUNTIME_UI_CATALOG_PATH,
    UI_CATALOG_PATH,
    VERIFICATION_PATH,
)
from .docs_api.types import parse_signature
from .models import Capability, CapabilityState, Risk, Route, SupportState
from .process import dependency_status
from .shared.pattern_exchange import (
    SCENE_REPLACEMENT_NOTICE,
    SCENE_REPLACING_PATTERN_APIS,
    is_scene_replacing_pattern_api,
)

READ_PREFIXES = ("Get", "Is", "Has", "Find", "List", "Count", "Query")
DESTRUCTIVE_WORDS = ("delete", "remove", "clear", "reset", "newproject")
# Workflows served by the ordinary authoring dispatcher only (no qualified binding).
AUTHORING_ONLY_WORKFLOWS = frozenset(
    {
        "import_obj_trim",
        "arrangement_context",
        "arrange_pattern",
        "list_graphic_styles",
        "place_graphic",
        "morph_patterns",
        "delete_patterns",
        "pattern_bounds_3d",
        "api_batch",
        "simulate_for",
        "observe_pattern_binding",
        "create_semantic_pattern",
        "semantic_sew",
        "set_semantic_grainline",
        "observe_semantic_arrangement",
        "arrange_semantic_pattern",
        "observe_material_inventory",
        "calibration_rectangle_2d_v1",
        "calibration_asymmetric_2d_v1",
        "observe_export_options_readonly_v1",
        "observe_calibration_targets_v1",
    }
)
EXTERNAL_WORDS = ("rest", "connect", "publish", "upload", "download", "goz", "ai")
RISK_SEVERITY = (Risk.READ_ONLY, Risk.MUTATING, Risk.DESTRUCTIVE, Risk.EXTERNAL)
RAW_PATTERN_JSON_IMPORT_NOTICE = SCENE_REPLACEMENT_NOTICE  # Backwards-compatible public name.

SPECIAL_SUPPORT = {
    "api.pattern_api.GetPatternSize": {
        "adapter": "api.pattern_api.GetPatternCount",
        "support": "implemented",
    },
    "api.pattern_api.RemovePin": {
        "preconditions": ["existing_pin_selection"],
    },
    "api.utility_api.CurrentlyThemeInCLO": {
        "preconditions": ["registered_python_clotheme_return_type"],
    },
    "api.rest_api.CallbackRestRequest": {
        "adapter": "workflow.rest_callback_request",
        "preconditions": ["confirmed_external_destination"],
    },
    "api.rest_api.CallbackRestMultiRequest": {
        "adapter": "workflow.rest_callback_multi_request",
        "preconditions": ["confirmed_external_destinations"],
    },
    "api.utility_api.GetStyleSheetCodeForWidget": {
        "preconditions": ["in_process_clo_widget_type"],
    },
    "api.utility_api.GetStyleSheetCodeForWidgetW": {
        "preconditions": ["in_process_clo_widget_type"],
    },
    "api.utility_api.UpdateCloStyleForPlugIn": {
        "preconditions": ["in_process_qwidget"],
    },
}

OBSERVED_API_NOTES = {
    **{
        f"api.pattern_api.{name}": SCENE_REPLACEMENT_NOTICE for name in SCENE_REPLACING_PATTERN_APIS
    },
    "api.pattern_api.GetArrangementList": (
        "Observed runtime behavior: returns arrangement data associated with the last-loaded "
        "owner; this does not guarantee the entries match the current arrangement dropdown. "
        "Use workflow.arrangement_context to inspect the available context."
    ),
    "api.import_api.ImportTrim": (
        "Observed runtime limitation: OBJ is unsupported by ImportTrim. "
        "Use workflow.import_obj_trim for OBJ trim import."
    ),
    "api.utility_api.SetGraphicStyleToGraphic": (
        "Observed runtime behavior: assigning a graphic style can reset the graphic layout. "
        "Read placement and dimensions before assignment and reapply the intended layout afterward."
    ),
    "api.pattern_api.GetPatternCount": (
        "Counts native cloth patterns only; imported trim objects are excluded. "
        "An unchanged pattern count does not show that a trim import failed."
    ),
}

DOMAIN_RULES = {
    "project": ("project", "zprj", "zpac", "importfile", "exportz"),
    "pattern": ("pattern", "point", "segment", "internalshape", "grading"),
    "sewing": ("sew", "seam", "stitch"),
    "fabric": ("fabric", "texture", "material", "substance", "colorway"),
    "avatar": ("avatar", "pose", "measure", "fitting"),
    "simulation": ("simulate", "simulation", "drape"),
    "animation": ("animation", "frame", "motion"),
    "render": ("render", "snapshot", "thumbnail", "turntable", "video", "camera"),
    "retopology": ("retop", "topology", "mesh"),
    "trim": ("trim", "button", "zipper", "piping", "graphic", "puckering"),
    "view": ("view", "display", "background", "show", "hide"),
    "connect_ai": ("rest", "connect", "ai", "upload", "download", "publish"),
}


def infer_domain(name: str, module: str = "") -> str:
    lowered = name.lower()
    for domain, words in DOMAIN_RULES.items():
        if any(word in lowered for word in words):
            return domain
    lowered_module = module.lower()
    for domain, words in DOMAIN_RULES.items():
        if any(word in lowered_module for word in words):
            return domain
    if module == "utility_api":
        return "scene"
    return "settings"


# Name-based inference misses these. They change MD's persistent configuration (registered
# scripts, base/asset/library folders) beyond the open document, so they need a confirmation;
# the read-only pair below only inspects a path and must not trigger safety checkpoints.
RISK_OVERRIDES = {
    "RegisterPythonScript": Risk.DESTRUCTIVE,
    "RegisterPythonScriptW": Risk.DESTRUCTIVE,
    "SetBasePath": Risk.DESTRUCTIVE,
    "SetAssetShareRoot": Risk.DESTRUCTIVE,
    "AddUserCustomLibraryFolder": Risk.DESTRUCTIVE,
    "AddUserCustomLibraryFolderW": Risk.DESTRUCTIVE,
    "CreateUserCustomLibrary": Risk.DESTRUCTIVE,
    "CleanFilePath": Risk.READ_ONLY,
    "ValidateCLOFile": Risk.READ_ONLY,
    "ValidateCLOFileW": Risk.READ_ONLY,
}


def infer_risk(name: str, module: str = "") -> Risk:
    if is_scene_replacing_pattern_api(module, name):
        return Risk.DESTRUCTIVE
    if module != "rest_api" and name in RISK_OVERRIDES:
        return RISK_OVERRIDES[name]
    if module != "rest_api" and name.startswith("RegisterPythonScript"):
        return Risk.DESTRUCTIVE
    tokens = {
        token.lower() for token in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|\d+", name)
    }
    if module == "rest_api" or tokens.intersection(EXTERNAL_WORDS):
        return Risk.EXTERNAL
    if tokens.intersection(DESTRUCTIVE_WORDS) or name.lower() == "newproject":
        return Risk.DESTRUCTIVE
    if name.startswith(READ_PREFIXES):
        return Risk.READ_ONLY
    return Risk.MUTATING


def infer_ui_risk(title: str, automation_id: str = "") -> Risk:
    names = [name for name in (title, automation_id.rsplit(".", 1)[-1]) if name]
    if not names:
        return Risk.MUTATING
    return max((infer_risk(name) for name in names), key=RISK_SEVERITY.index)


def capability_id(module: str, function: str) -> str:
    return f"api.{module}.{function}"


class CapabilityRegistry:
    def __init__(
        self,
        official_path: Path = OFFICIAL_MANIFEST_PATH,
        runtime_path: Path = RUNTIME_MANIFEST_PATH,
        ui_path: Path = UI_CATALOG_PATH,
        runtime_ui_path: Path = RUNTIME_UI_CATALOG_PATH,
        dependency_provider=None,
        verification_root: Path | None = None,
    ) -> None:
        self.official_path = official_path
        self.runtime_path = runtime_path
        self.ui_path = ui_path
        self.runtime_ui_path = runtime_ui_path
        self.dependency_provider = dependency_provider or dependency_status
        self.verification_path = (
            verification_root / "verification.json" if verification_root else VERIFICATION_PATH
        )
        self.capability_verification_path = (
            verification_root / "capability-verification.json"
            if verification_root
            else CAPABILITY_VERIFICATION_PATH
        )
        self._capabilities: dict[str, Capability] = {}
        self._runtime_validated = True  # offline inspection may read historical catalogs
        self.reload()

    def validate_runtime(self, valid: bool) -> None:
        """Engine binds discovery to its selected live instance before using the catalog."""
        if self._runtime_validated != valid:
            self._runtime_validated = valid
            self.reload()

    def reload(self) -> None:
        capabilities: dict[str, Capability] = {}
        official = read_json(self.official_path, {}) or {}
        runtime = (read_json(self.runtime_path, {}) or {}) if self._runtime_validated else {}
        runtime_names: set[tuple[str, str]] = set()
        runtime_modules = runtime.get("modules", {}) if isinstance(runtime, dict) else {}
        for module, details in runtime_modules.items():
            if details.get("available") is False:
                continue
            for item in details.get("functions", []):
                runtime_names.add((module, str(item.get("name", ""))))

        for module, details in official.get("modules", {}).items():
            for item in details.get("functions", []):
                function = str(item["name"])
                state = (
                    CapabilityState.PRESENT
                    if (module, function) in runtime_names
                    else CapabilityState.UNAVAILABLE
                    if module in runtime_modules
                    else CapabilityState.CONDITIONAL
                )
                cap = Capability(
                    id=capability_id(module, function),
                    title=f"{module}.{function}",
                    domain=infer_domain(function, module),
                    route=Route.PYTHON_API,
                    risk=infer_risk(function, module),
                    state=state,
                    support=(
                        SupportState.UNAVAILABLE
                        if state == CapabilityState.UNAVAILABLE
                        else SupportState.IMPLEMENTED
                    ),
                    module=module,
                    function=function,
                    signatures=list(item.get("signatures", [])),
                    description=str(item.get("doc", ""))[:4000],
                    documented=True,
                    present=(
                        True
                        if (module, function) in runtime_names
                        else False
                        if module in runtime_modules
                        else None
                    ),
                    runtime_presence=(
                        "present"
                        if (module, function) in runtime_names
                        else "absent"
                        if module in runtime_modules
                        else "unprobed"
                    ),
                )
                capabilities[cap.id] = cap

        for module, details in runtime_modules.items():
            if details.get("available") is False:
                continue
            for item in details.get("functions", []):
                function = str(item.get("name", ""))
                if not function.isidentifier() or function.startswith("_"):
                    continue
                cap_id = capability_id(module, function)
                if cap_id in capabilities:
                    cap = capabilities[cap_id]
                    runtime_signatures = list(item.get("signatures", []))
                    if runtime_signatures and set(runtime_signatures) != set(cap.signatures):
                        cap.state = CapabilityState.VERSION_CHANGED
                        cap.signatures = runtime_signatures
                    if item.get("doc"):
                        cap.description = str(item["doc"])[:4000]
                    continue
                capabilities[cap_id] = Capability(
                    id=cap_id,
                    title=f"{module}.{function}",
                    domain=infer_domain(function, module),
                    route=Route.PYTHON_API,
                    risk=infer_risk(function, module),
                    state=CapabilityState.PRESENT,
                    present=True,
                    runtime_presence="present",
                    support=SupportState.CONDITIONAL,
                    module=module,
                    function=function,
                    signatures=list(item.get("signatures", [])),
                    description=str(item.get("doc", ""))[:4000],
                    preconditions=[
                        "Runtime discovery establishes presence only; an executable binding "
                        "must be resolved independently."
                    ],
                )

        for catalog_path in (self.ui_path, self.runtime_ui_path):
            ui_catalog = read_json(catalog_path, {}) or {}
            for item in ui_catalog.get("capabilities", []):
                capability = Capability.model_validate(item)
                if catalog_path == self.runtime_ui_path and capability.selector:
                    inferred = infer_ui_risk(
                        str(capability.selector.get("title") or ""),
                        str(capability.selector.get("automation_id") or ""),
                    )
                    capability.risk = max(capability.risk, inferred, key=RISK_SEVERITY.index)
                capabilities[capability.id] = capability

        workflows = (
            Capability(
                id="workflow.list_graphic_styles",
                title="List graphic styles",
                domain="trim",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.place_graphic",
                title="Place a graphic on a pattern",
                domain="trim",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Place a graphic using native face values without a universal face remapping. "
                    "Style assignment can reset layout; preserve the intended placement and "
                    "dimensions."
                ),
            ),
            Capability(
                id="workflow.import_obj_trim",
                title="Import an OBJ as trim",
                domain="trim",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description="Import OBJ trim through the native OBJ route; ImportTrim does not "
                "support OBJ.",
            ),
            Capability(
                id="workflow.arrangement_context",
                title="Read arrangement owner context",
                domain="avatar",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
                description=(
                    "Inspect arrangement context. The native arrangement list is associated with "
                    "the last-loaded owner and is not guaranteed to match the current dropdown."
                ),
            ),
            Capability(
                id="workflow.arrange_pattern",
                title="Arrange a cloth pattern",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.morph_patterns",
                title="Move pattern outline points in place",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Move all outline points of named patterns to new positions in one dispatch, "
                    "keeping topology and seams; refuses self-intersecting substeps and verifies "
                    "by point readback. Bezier controls are not outline points."
                ),
            ),
            Capability(
                id="workflow.delete_patterns",
                title="Delete patterns by name",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.DESTRUCTIVE,
                state=CapabilityState.ADAPTED,
                description=(
                    "Delete uniquely named patterns, re-verifying each name immediately before its "
                    "delete and confirming the surviving catalog afterwards."
                ),
            ),
            Capability(
                id="workflow.pattern_bounds_3d",
                title="Per-pattern 3D bounds",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
                description=(
                    "Named OBJ face-group bounds in unqualified native export coordinates; "
                    "optional name_prefix filter. Physical units, basis and native pattern "
                    "identity require separate evidence."
                ),
            ),
            Capability(
                id="workflow.semantic_sew",
                title="Sew and read back semantic outer edges",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Re-observe two qualified straight outer-edge bindings, check the complete "
                    "native seam inventory and length policy, sew once and verify the actual "
                    "relation. Identical reuse requires an explicit policy. Partial intervals "
                    "remain unavailable without matching native effect evidence."
                ),
            ),
            Capability(
                id="workflow.set_semantic_grainline",
                title="Set and read back a semantic grainline",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Set a panel grain vector once after re-observing its semantic geometry, "
                    "then verify native angle and target readbacks. Requires independent "
                    "zero-axis, handedness and period evidence for the exact runtime; "
                    "degree-valued getters alone do not qualify this route."
                ),
            ),
            Capability(
                id="workflow.observe_semantic_arrangement",
                title="Observe calibrated avatar landmark metadata",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
                description=(
                    'Read the current avatar and arrangement catalogue against source-installed '
                    'landmark calibration; does not verify realized 3D placement.'
                ),
            ),
            Capability(
                id="workflow.arrange_semantic_pattern",
                title="Arrange a semantic pattern with metadata readback",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    'Convert a calibrated landmark-local offset and local-Z rotation to exact '
                    'native integer parameters; set arrangement and layer once per setter, then '
                    'verify metadata and semantic target. Physical placement and strengthen '
                    'state require separate evidence.'
                ),
            ),
            Capability(
                id="workflow.observe_material_inventory",
                title="Observe global fabric inventory and panel assignments",
                domain="fabric",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
                description=(
                    'Read every global fabric and current panel assignment with bounded exact '
                    'native contracts. Source equivalence, hidden properties, colorways and face'
                    ' assignment remain separate requirements.'
                ),
            ),
            Capability(
                id="workflow.create_semantic_pattern",
                title="Create and read back a semantic pattern",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Create a qualified straight outer contour once, prove the returned index "
                    "is newly added before naming it, then read back its geometry and edge "
                    "addresses. Unknown creation effects are retained without replay or cleanup."
                ),
            ),
            Capability(
                id="workflow.observe_pattern_binding",
                title="Observe semantic outer-edge bindings",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
                description=(
                    "Read the named pattern's straight outer edges and native lengths, then "
                    "bind semantic edge IDs to unique native addresses. Requires a measured "
                    "unit contract for the exact running executable; unsupported geometry "
                    "or ambiguous matches are refused. Does not qualify sewing effects."
                ),
            ),
            Capability(
                id="workflow.api_batch",
                title="Batch of native API calls in one dispatch",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Run many allow-listed python_api calls inside MD in one request "
                    "(md_api_batch). Each call is validated like md_api_invoke; later calls may "
                    "reference earlier "
                    "results with {'$ref': id}; the batch risk is the highest call risk."
                ),
            ),
            Capability(
                id="workflow.simulate_for",
                title="Time-budgeted simulation slice",
                domain="simulation",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
                description=(
                    "Run Simulate in <=10-step native calls inside MD until the requested steps "
                    "or a time budget (default 1.5 s); used by md_simulation_run."
                ),
            ),
            Capability(
                id="workflow.scene_info",
                title="Scene information",
                domain="scene",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.runtime_manifest",
                title="Runtime API manifest probe",
                domain="settings",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.checkpoint",
                title="Save guarded project checkpoint",
                domain="project",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.list_patterns",
                title="List pattern pieces",
                domain="pattern",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
            ),
            Capability(
                id="workflow.list_fabrics",
                title="List fabrics",
                domain="fabric",
                route=Route.WORKFLOW,
                risk=Risk.READ_ONLY,
                state=CapabilityState.ADAPTED,
            ),
            *[
                Capability(
                    id="workflow." + workflow,
                    title=title,
                    domain="settings",
                    route=Route.WORKFLOW,
                    risk=Risk.READ_ONLY,
                    state=CapabilityState.CONDITIONAL,
                    preconditions=["matching in-process Qt binding bundle installed"],
                )
                for workflow, title in (
                    ("qt_snapshot", "Read paginated native Qt objects"),
                    ("qt_animation_state", "Read native Qt animation controls"),
                    ("qt_action_state", "Read a native Qt action state"),
                    ("qt_object_meta", "Read native Qt object metadata"),
                )
            ],
            Capability(
                id="workflow.rest_callback_request",
                title="Guarded asynchronous REST callback request",
                domain="connect_ai",
                route=Route.WORKFLOW,
                risk=Risk.EXTERNAL,
                state=CapabilityState.CONDITIONAL,
                dependency="external_endpoint",
            ),
            Capability(
                id="workflow.qt_retopology",
                title="Apply native retopology to a guarded pattern",
                domain="retopology",
                route=Route.WORKFLOW,
                risk=Risk.MUTATING,
                state=CapabilityState.CONDITIONAL,
                preconditions=["native Qt bundle and captured retopology dialog installed"],
            ),
            Capability(
                id="workflow.rest_callback_multi_request",
                title="Guarded asynchronous REST callback batch",
                domain="connect_ai",
                route=Route.WORKFLOW,
                risk=Risk.EXTERNAL,
                state=CapabilityState.CONDITIONAL,
                dependency="external_endpoint",
            ),
        )
        for capability in workflows:
            capabilities[capability.id] = capability

        deps = self.dependency_provider()
        for cap in capabilities.values():
            note = OBSERVED_API_NOTES.get(cap.id)
            if cap.module == "export_api" and (cap.function or "").startswith(
                ("ExportOBJ", "ExportFBX", "ExportUSD", "ExportAlembic", "ExportGLTF")
            ):
                note = (
                    "Exports may contain generic mesh labels such as Mesh; these labels are not "
                    "stable native object identities and must not be used alone to match source "
                    "objects."
                )
            if note:
                cap.description = f"{cap.description}\n\n{note}".strip()
            if cap.state == CapabilityState.CONDITIONAL:
                cap.support = SupportState.CONDITIONAL
            elif cap.state == CapabilityState.UNAVAILABLE:
                cap.support = SupportState.UNAVAILABLE
            if cap.dependency and deps.get(cap.dependency, {}).get("available") is False:
                cap.state = CapabilityState.UNAVAILABLE
                cap.support = SupportState.UNAVAILABLE
        verification_records = read_json(self.capability_verification_path, {}) or {}
        for cap_id, special in SPECIAL_SUPPORT.items():
            if cap_id not in capabilities:
                continue
            if special.get("support") == "implemented":
                capabilities[cap_id].state = CapabilityState.ADAPTED
                capabilities[cap_id].support = SupportState.IMPLEMENTED
            else:
                capabilities[cap_id].state = CapabilityState.CONDITIONAL
                capabilities[cap_id].support = SupportState.CONDITIONAL
            capabilities[cap_id].adapter = special.get("adapter")
            capabilities[cap_id].preconditions = list(special.get("preconditions", []))
        for cap_id, record in verification_records.items():
            if cap_id not in capabilities:
                continue
            if str(record.get("status", "")).startswith("conditional_"):
                capabilities[cap_id].state = CapabilityState.CONDITIONAL
                capabilities[cap_id].support = SupportState.CONDITIONAL
                details = record.get("details", {})
                if isinstance(details, dict) and details.get("precondition"):
                    capabilities[cap_id].dependency = str(details["precondition"])
        # An exact observed native signature can establish a return contract, never its
        # scene effect. Historical verification files are not current-instance receipts.
        from .shared.api_returns import resolve_return_contract

        for cap in capabilities.values():
            if cap.route == Route.PYTHON_API and cap.present:
                cap.contract_checked = (
                    resolve_return_contract(cap.module, cap.function, "\n".join(cap.signatures))
                    != "Unresolved"
                )
        self._capabilities = capabilities

    def all(self) -> list[Capability]:
        return sorted(self._capabilities.values(), key=lambda item: item.id)

    def get(self, cap_id: str) -> Capability:
        try:
            return self._capabilities[cap_id]
        except KeyError:
            raise LookupError(f"Unknown capability: {cap_id}") from None

    def search(
        self,
        query: str = "",
        *,
        domain: str | None = None,
        route: Route | None = None,
        state: CapabilityState | None = None,
        limit: int = 8,
        runtime: str = "offline",
    ) -> list[Capability]:
        words = [word for word in re.split(r"\s+", query.lower().strip()) if word]
        matches = []
        for capability in self.all():
            haystack = (
                f"{capability.id} {capability.function or ''} {capability.title} "
                f"{capability.description} " + " ".join(capability.signatures)
            ).lower()
            if words and not all(word in haystack for word in words):
                continue
            if domain and capability.domain != domain:
                continue
            if route and capability.route != route:
                continue
            if state and capability.state != state:
                continue
            matches.append(capability)
        exact = query.strip().casefold()
        matches.sort(
            key=lambda item: (
                not (exact and exact in {item.id.casefold(), (item.function or '').casefold()}),
                not self._execution_availability(item, runtime)["executable"],
                item.route != Route.WORKFLOW,
                item.id,
            )
        )
        return matches[: max(1, min(limit, 500))]

    def _execution_availability(self, capability: Capability, runtime: str) -> dict[str, Any]:
        """Describe routing readiness, never claim a connected or verified native session."""
        status, reason = "available", "Runtime route available; normal guards still apply."
        authoring_only = {f"workflow.{name}" for name in AUTHORING_ONLY_WORKFLOWS}
        if (
            capability.state == CapabilityState.UNAVAILABLE
            or capability.support == SupportState.UNAVAILABLE
        ):
            status, reason = "unavailable", "Capability or dependency unavailable in the catalog."
        elif (
            runtime not in {"windows_legacy", "authoring", "windows_v3", "candidate_v4"}
            and capability.route != Route.LOCAL
        ):
            status, reason = "unavailable", "A live runtime is required."
        elif runtime in {"windows_v3", "candidate_v4"} and capability.route != Route.LOCAL:
            if capability.id in authoring_only:
                status, reason = "unavailable", "AUTHORING_RUNTIME_REQUIRED"
            else:
                status, reason = (
                    "conditional",
                    'Installed binding and runtime authority must be resolved; catalog '
                    'presence is insufficient.',
                )
        elif (
            capability.state == CapabilityState.CONDITIONAL
            or capability.support == SupportState.CONDITIONAL
        ):
            status, reason = (
                "conditional",
                "Capability prerequisites or executable binding remain conditional.",
            )
        elif capability.route == Route.PYTHON_API and capability.runtime_presence != "present":
            adapter = self._capabilities.get(capability.adapter or "")
            if adapter is None or adapter.runtime_presence != "present":
                status, reason = "conditional", "Runtime API presence has not been established."
        elif capability.preconditions or capability.dependency:
            status, reason = "conditional", "Runtime prerequisites must be satisfied."
        return {"status": status, "executable": status == "available", "reason": reason}

    @staticmethod
    def _required_inputs(capability: Capability) -> dict[str, Any]:
        workflow_inputs = {
            "workflow.scene_info": [],
            "workflow.runtime_manifest": [],
            "workflow.list_patterns": [],
            "workflow.list_fabrics": [],
            "workflow.list_graphic_styles": [],
            "workflow.arrangement_context": [],
            "workflow.checkpoint": ["path"],
            "workflow.import_obj_trim": ["path"],
            "workflow.morph_patterns": ["edits=[{pattern_name, points=[[x, y], ...]}]"],
            "workflow.delete_patterns": ["names"],
            "workflow.pattern_bounds_3d": [],
            "workflow.observe_pattern_binding": ["pattern_index", "panel_id", "name", "paths"],
            "workflow.create_semantic_pattern": ["panel_id", "name", "paths"],
            "workflow.semantic_sew": ["seam", "bindings"],
            "workflow.set_semantic_grainline": ["binding", "vector"],
            "workflow.observe_semantic_arrangement": [],
            "workflow.arrange_semantic_pattern": ["binding", "placement"],
            "workflow.observe_material_inventory": [],
            "workflow.api_batch": ["calls=[{id, module, function, args, kwargs, expect}]"],
            "workflow.simulate_for": ["steps", "chunk", "budget_ms"],
            "workflow.arrange_pattern": [
                "pattern_index",
                "pattern_name",
                "arrangement_name",
                "position",
                "orientation",
                "shape",
            ],
            "workflow.place_graphic": [
                "pattern_index",
                "expected_pattern_name",
                "x",
                "y",
                "width",
                "height",
                "rotation",
                "z_offset",
                "image_path OR (style_index + expected_style_name)",
                "face_raw OR (face + face_mapping)",
            ],
        }
        if capability.id in workflow_inputs:
            return {"status": "known", "names": workflow_inputs[capability.id]}
        signatures = [parse_signature(raw) for raw in capability.signatures]
        if not signatures or any(item.status != "parsed" for item in signatures):
            return {"status": "unknown", "describe": "md_capability_describe"}
        alternatives = []
        for signature in signatures:
            names = [
                parameter.name
                for parameter in signature.parameters
                if parameter.default_raw is None
            ]
            if names not in alternatives:
                alternatives.append(names)
        if len(alternatives) == 1:
            return {"status": "known", "names": alternatives[0]}
        return {
            "status": "overloads",
            "alternatives": alternatives[:3],
            "overload_count": len(alternatives),
        }

    def search_summary(
        self,
        query: str = "",
        *,
        domain: str | None = None,
        route: Route | None = None,
        state: CapabilityState | None = None,
        limit: int = 8,
        runtime: str = "offline",
    ) -> dict[str, Any]:
        """Compact discovery; get() retains the full original Capability contract."""
        matches = self.search(
            query, domain=domain, route=route, state=state, limit=limit, runtime=runtime
        )
        entries = []
        for capability in matches:
            entrypoint = {
                Route.PYTHON_API: "md_api_invoke",
                Route.WORKFLOW: "md_workflow_execute",
                Route.UI_AUTOMATION: "md_ui_invoke",
                Route.LOCAL: "md_capability_describe",
            }[capability.route]
            if capability.risk == Risk.READ_ONLY and capability.id in {
                "workflow.ping",
                "workflow.scene_info",
                "workflow.list_patterns",
                "workflow.list_fabrics",
                "workflow.arrangement_context",
                "workflow.list_graphic_styles",
                "workflow.qt_snapshot",
                "workflow.qt_animation_state",
                "workflow.qt_action_state",
                "workflow.qt_object_meta",
            }:
                entrypoint = "md_read"
            availability = self._execution_availability(capability, runtime)
            entries.append(
                {
                    "id": capability.id,
                    "description": " ".join((capability.description or capability.title).split())[
                        :200
                    ],
                    "execution_availability": availability,
                    "recommended_entrypoint": entrypoint,
                    "required_inputs": self._required_inputs(capability),
                    "risk": capability.risk.value,
                }
            )
        return {"count": len(entries), "runtime": runtime, "capabilities": entries}

    def coverage(self) -> dict[str, Any]:
        capabilities = self.all()
        by_state = Counter(item.state.value for item in capabilities)
        by_support = Counter(item.support.value for item in capabilities)
        by_route = Counter(item.route.value for item in capabilities)
        by_domain = Counter(item.domain for item in capabilities)
        unclassified = [item.id for item in capabilities if not item.domain or not item.route]
        unsupported_classification = [
            item.id
            for item in capabilities
            if item.support
            not in {
                SupportState.IMPLEMENTED,
                SupportState.CONDITIONAL,
                SupportState.UNAVAILABLE,
            }
        ]
        verification = read_json(self.verification_path, {}) or {}
        capability_verification = read_json(self.capability_verification_path, {}) or {}
        current_dependencies = self.dependency_provider()
        unavailable_dependencies = [
            item for item in capabilities if item.support == SupportState.UNAVAILABLE
        ]
        unjustified_unavailable = [
            item.id
            for item in unavailable_dependencies
            if not item.dependency
            or current_dependencies.get(item.dependency, {}).get("available") is not False
        ]
        conditional_preconditions = {
            capability_id
            for capability_id, record in capability_verification.items()
            if str(record.get("status", "")).startswith("conditional_")
        }
        required = [
            item
            for item in capabilities
            if item.state not in {CapabilityState.CONDITIONAL, CapabilityState.UNAVAILABLE}
            and item.risk != Risk.EXTERNAL
            and item.id not in conditional_preconditions
        ]
        live_verified = []
        selector_verified = []
        for item in required:
            status = capability_verification.get(item.id, {}).get("status")
            if status == "live_verified":
                live_verified.append(item.id)
            elif item.route == Route.UI_AUTOMATION and status == "selector_verified":
                selector_verified.append(item.id)
        verification_satisfied = set(live_verified) | set(selector_verified)
        live_failed = [
            item.id
            for item in required
            if capability_verification.get(item.id, {}).get("status") == "live_failed"
        ]
        unverified_required = [
            item.id for item in required if item.id not in verification_satisfied
        ]
        runtime_api_discovered = self.runtime_path.is_file()
        runtime_ui_discovered = self.runtime_ui_path.is_file()
        live_dispatcher_verified = bool(verification.get("live_dispatcher_verified"))
        mcp_handshake_verified = bool(verification.get("mcp_handshake_verified"))
        gate_passed = (
            not unclassified
            and not unsupported_classification
            and not unjustified_unavailable
            and runtime_api_discovered
            and runtime_ui_discovered
            and live_dispatcher_verified
            and mcp_handshake_verified
            and not unverified_required
        )
        return {
            "total": len(capabilities),
            "by_state": dict(sorted(by_state.items())),
            "by_support": dict(sorted(by_support.items())),
            "by_route": dict(sorted(by_route.items())),
            "by_domain": dict(sorted(by_domain.items())),
            "unclassified": unclassified,
            "unsupported_classification": unsupported_classification,
            "unavailable_dependencies": [
                {
                    "capability_id": item.id,
                    "dependency": item.dependency,
                    "status": current_dependencies.get(item.dependency or "", {}),
                }
                for item in unavailable_dependencies
            ],
            "unjustified_unavailable": unjustified_unavailable,
            "runtime_api_discovered": runtime_api_discovered,
            "runtime_ui_discovered": runtime_ui_discovered,
            "live_dispatcher_verified": live_dispatcher_verified,
            "mcp_handshake_verified": mcp_handshake_verified,
            "required_live_verification_count": len(required),
            "live_verified_count": len(live_verified),
            "selector_verified_count": len(selector_verified),
            "live_failed": live_failed,
            "conditional_precondition_count": len(conditional_preconditions),
            "conditional_preconditions": sorted(conditional_preconditions),
            "unverified_required_count": len(unverified_required),
            "unverified_required_sample": unverified_required[:100],
            "gate_passed": gate_passed,
            "gate_definition": (
                "No unclassified support or unjustified unavailable capability, current runtime "
                "API and UI catalogs present, current live dispatcher plus MCP handshake verified, "
                "and every required local capability has route-appropriate verification. "
                "Unavailable external hardware must have an explicit detected dependency record."
            ),
        }

    def save_runtime(self, runtime_manifest: dict[str, Any]) -> None:
        atomic_write_json(self.runtime_path, runtime_manifest)
        self._runtime_validated = True
        self.reload()

    def save_runtime_ui(
        self, capabilities: list[dict[str, Any]], controls: list[dict[str, Any]]
    ) -> None:
        atomic_write_json(
            self.runtime_ui_path,
            {"capabilities": capabilities, "controls": controls},
        )
        self.reload()
