"""Installed finalizer profiles and their code-owned observation providers.

Configuration selects an installed provider; it cannot supply Python callbacks
or qualify editable semantics. Fresh runtimes rebuild these objects rather than
depending on adapters left on an earlier, unrelated NativeSession.
"""

from abc import ABC, abstractmethod
from copy import deepcopy
from pathlib import Path

from .broker.generated_finalizer import GeneratedFinalizerSource
from .generated_candidates import EvidenceRejected
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes


def _require(condition, reason):
    if not condition:
        raise EvidenceRejected(reason)


class GeneratedFinalizerObservationSource(ABC):
    """Code-installed collector AND original-record reader, never wire data.

    A provider must preserve expected feature/measurement bindings and decode
    original getter and consumer receipts again in authenticate_collected.
    Snapshot provenance alone is not editable-project qualification.
    """

    @abstractmethod
    def preflight(self, session, selection): ...

    @abstractmethod
    def semantic_operations(self, session, selection): ...

    def observation_operations(self, session, selection):
        """Finite exact artifact writes; never relabeled as scene reads."""
        return ()

    @abstractmethod
    def collect(self, session, stages, selection, reopened): ...

    @abstractmethod
    def delivery_adapters(self, session, selection, observed): ...

    @abstractmethod
    def authenticate_collected(self, session, selection, retained, stages_receipts):
        """Pure reader returning a same-session ObservedSnapshot.

        retained is the original collected mapping plus _generated_delivery
        containing parent observer/export/consumer journals. Reconstruct the
        original observation from signed getter receipts and independently
        qualify those artifact-bound observer results. Do not call MD or the
        consumer; return the collected mapping without that reserved key.
        """


def installed_observation_sources(bridge):
    """Fixed installed code only; configuration never names an import path."""
    from .generated_observation_provider import build_generated_observation_provider
    from .installed_generated_bundle import GENERATED_BUNDLE

    provider = build_generated_observation_provider(bridge, installed_bundle=GENERATED_BUNDLE)
    return {provider.source_id: provider}


class InstalledGeneratedFinalizerSource(GeneratedFinalizerSource):
    def __init__(self, bridge, config, provider):
        _require(
            isinstance(provider, GeneratedFinalizerObservationSource),
            "GENERATED_FINALIZER_INSTALLED_OBSERVATION_SOURCE_REQUIRED",
        )
        self.bridge, self.config, self.provider = bridge, deepcopy(config), provider

    def _same_session(self, session):
        from .native_runtime import NativeSession

        _require(
            type(session) is NativeSession and session.bridge is self.bridge,
            "GENERATED_FINALIZER_INSTALLED_SESSION_CHANGED",
        )

    def _snapshot(self, session, value):
        _require(
            type(value) is ObservedSnapshot and value.source is session,
            "GENERATED_FINALIZER_OBSERVATION_SOURCE_CHANGED",
        )
        return value

    def preflight(self, session, selection):
        self._same_session(session)
        return self._snapshot(session, self.provider.preflight(session, selection))

    def prepare_outputs(self, session, selection):
        from .garment_specs import GarmentOutputProfile
        from .generated_delivery_completion import prepare_outputs
        from .presets.export_profiles import ReviewedExportBinding, profile_from_mapping

        self._same_session(session)
        self.preflight(session, selection)  # Installed prerequisites only, no SDK.
        output = GarmentOutputProfile.model_validate(self.config["output_profile"])
        if output.retopology or output.skinned or "gltf" in output.formats:
            from .generated_derived_delivery import prepare_derived_outputs

            seeds = [
                op
                for op in self.observation_operations(session, selection)
                if op.get("module") == "export_api" and op.get("function") == "ExportOBJW"
            ]
            _require(len(seeds) == 1, "GENERATED_DERIVED_EXACT_OBJ_SEED_REQUIRED")
            return self._bind_config(
                prepare_derived_outputs(
                    session, selection, output, self.config, seed_operation=seeds[0]
                )
            )
        profiles, bindings = {}, {}
        identifiers = self.config["export_profiles"]
        _require(
            type(identifiers) is dict and set(identifiers) == set(output.formats),
            "GENERATED_FINALIZER_INSTALLED_OUTPUTS_CHANGED",
        )
        fingerprint = None
        for format, identifier in identifiers.items():
            entry = self.bridge.domain_profiles.get("export", {}).get(identifier)
            _require(
                type(entry) is dict and "profile" in entry and "binding" in entry,
                "GENERATED_FINALIZER_INSTALLED_EXPORT_UNAVAILABLE:" + format,
            )
            profile = profile_from_mapping(entry["profile"])
            values = deepcopy(entry["binding"])
            for key in ("inactive_fields", "unavailable_fields"):
                values[key] = frozenset(values.get(key, ()))
            binding = ReviewedExportBinding(**values)
            _require(
                fingerprint in (None, binding.runtime_fingerprint),
                "GENERATED_FINALIZER_EXPORT_RUNTIME_CHANGED",
            )
            fingerprint = binding.runtime_fingerprint
            profiles[format], bindings[format] = profile, binding
        if fingerprint is None:
            # ZPRJ-only delivery still binds the observed acquisition runtime.
            native = self.bridge.bindings.get("api.import_api.ImportZprjW", {})
            fingerprint = native.get("runtime_fingerprint")
        root = Path(self.config["output_root"]).resolve()
        _require(
            any(
                root == path.resolve() or root.is_relative_to(path.resolve())
                for path in self.bridge.output_roots
            ),
            "GENERATED_FINALIZER_OUTPUT_ROOT_UNAPPROVED",
        )
        return self._bind_config(
            prepare_outputs(
                selection,
                output,
                profiles=profiles,
                bindings=bindings,
                native_bindings=self.bridge.bindings,
                runtime_fingerprint=fingerprint,
                output_root=root,
            )
        )

    def _bind_config(self, prepared):
        from .generated_delivery_completion import PreparedOutputs
        from .shared.codec import digest

        plan = prepared.plan()
        plan["source_configuration_sha256"] = digest(self.config)
        return PreparedOutputs(
            canonical_bytes(plan).decode("utf-8"), prepared.profiles, prepared.bindings
        )

    def semantic_operations(self, session, selection):
        self._same_session(session)
        operations = self.provider.semantic_operations(session, selection)
        _require(
            type(operations) is tuple and len(operations) <= 1024,
            "GENERATED_FINALIZER_FINITE_SEMANTIC_OPERATIONS_REQUIRED",
        )
        seen = set()
        for operation in operations:
            _require(
                type(operation) is dict and operation.get("kind") == "api",
                "GENERATED_FINALIZER_EXACT_SEMANTIC_OPERATION_REQUIRED",
            )
            binding = self.bridge.bindings.get(operation.get("capability_id"))
            _require(
                type(binding) is dict
                and binding.get("return_rule") == "GetterValue"
                and set(binding.get("effects", ())) == {"scene_read"},
                "GENERATED_FINALIZER_READ_ONLY_SEMANTIC_BINDING_REQUIRED",
            )
            encoded = canonical_bytes(operation)
            _require(encoded not in seen, "GENERATED_FINALIZER_DUPLICATE_SEMANTIC_OPERATION")
            seen.add(encoded)
        return deepcopy(operations)

    def collect(self, session, stages, selection, reopened):
        self._same_session(session)
        _require(
            stages.session is session and stages.budget is session.current_native_budget,
            "GENERATED_FINALIZER_COLLECTOR_PARENT_CHANGED",
        )
        return self._snapshot(session, self.provider.collect(session, stages, selection, reopened))

    def observation_operations(self, session, selection):
        self._same_session(session)
        operations = self.provider.observation_operations(session, selection)
        _require(
            type(operations) is tuple and len(operations) <= 1024,
            "GENERATED_FINITE_OBSERVATION_WRITES_REQUIRED",
        )
        for operation in operations:
            _require(
                operation.get("kind") == "api"
                and (operation.get("module"), operation.get("function"))
                in {("pattern_api", "ExportPatternJSON"), ("export_api", "ExportOBJW")},
                "GENERATED_EXACT_OBSERVATION_EXPORT_REQUIRED",
            )
        return deepcopy(operations)

    def delivery_adapters(self, session, selection, observed):
        self._same_session(session)
        self._snapshot(session, observed)
        return self.provider.delivery_adapters(session, selection, observed)

    def authenticate_collected(self, session, selection, retained, stages_receipts):
        self._same_session(session)
        return self._snapshot(
            session,
            self.provider.authenticate_collected(session, selection, retained, stages_receipts),
        )


def build_installed_finalizer_sources(bridge):
    """SDK-free reconstruction from installed profiles on every fresh runtime."""
    profiles = bridge.domain_profiles.get("generated_finalizer", {})
    _require(type(profiles) is dict, "GENERATED_FINALIZER_INSTALLED_PROFILES_INVALID")
    if not profiles:
        # Discovery/calibration must run before measured production inputs can
        # exist. No configured production profile means no provider to load.
        return {}
    providers = installed_observation_sources(bridge)
    _require(
        type(providers) is dict
        and all(
            type(key) is str and key and isinstance(value, GeneratedFinalizerObservationSource)
            for key, value in providers.items()
        ),
        "GENERATED_FINALIZER_INSTALLED_PROVIDER_REGISTRY_INVALID",
    )
    result = {}
    for profile_id, config in profiles.items():
        _require(
            type(profile_id) is str
            and profile_id
            and type(config) is dict
            and config.get("kind") == "generated_finalizer_v1",
            "GENERATED_FINALIZER_INSTALLED_PROFILE_INVALID",
        )
        provider = providers.get(config.get("source_id"))
        if provider is not None:
            result[profile_id] = InstalledGeneratedFinalizerSource(bridge, config, provider)
    return result
