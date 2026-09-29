"""Fixed final-closeout journeys inside an existing broker mutation job.

No arbitrary native operation is accepted from payload. Installed profile code,
typed geometry/import adapters, ownership policy and native postconditions remain
authoritative. Unknown native outcomes never trigger automatic restore/replay.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from ..atomic import sha256_file
from ..fabric_checkpoint import returned
from ..geometry_inspection import inspect_pattern_geometry
from ..shared.arrangement import select_arrangement

FINAL_SCENARIOS = frozenset(
    {
        "final.recipe",
        "final.garment",
        "final.arrangement",
        "final.image",
        "final.integrated",
        "final.simulation",
        "final.animation",
        "final.advanced",
    }
)


def _fields(value, required, optional=()):
    if (
        type(value) is not dict
        or not set(required) <= value.keys()
        or value.keys() - set(required) - set(optional)
    ):
        raise ValueError("FINAL_SCENARIO_FIELDS_INVALID")


class FinalScenarioRunner:
    def __init__(self, context, session, restore_checkpoint):
        self.context, self.session, self.restore_checkpoint = context, session, restore_checkpoint
        self.report = {
            "status": "running",
            "native_results": [],
            "observations": {},
            "unavailable_contracts": [],
        }

    def require(self, *capabilities):
        missing = [cap for cap in capabilities if cap not in self.session.bridge.bindings]
        if missing:
            raise ValueError("FINAL_REVIEWED_BINDING_UNAVAILABLE:" + ",".join(missing))

    def call(self, module, function, args=(), preconditions=()):
        self.require(f"api.{module}.{function}")
        result = self.session.call(
            {
                "kind": "api",
                "capability_id": f"api.{module}.{function}",
                "module": module,
                "function": function,
                "workflow": None,
                "args": list(args),
                "kwargs": {},
            },
            observed_preconditions=tuple(preconditions),
            timeout=120,
        )
        self.report["native_results"].append(result)
        if result.get("effect_state") == "unknown" or result.get("transport_state") != "responded":
            raise ValueError("FINAL_NATIVE_OUTCOME_UNKNOWN")
        return returned(result)

    def source(self, value):
        _fields(value, {"path", "sha256"})
        path = Path(value["path"]).resolve(strict=True)
        if sha256_file(path) != value["sha256"]:
            raise ValueError("FINAL_SOURCE_HASH_CHANGED")
        # Read paths still pass through the installed binding and broker policy.
        return path

    def import_garment(self, source):
        from ..garment_import_probe import garment_import_binding

        self.require("api.import_api.ImportZpac")
        path = self.source(source)
        if path.suffix.lower() != ".zpac":
            raise ValueError("FINAL_GARMENT_REQUIRES_REVIEWED_ZPAC_IMPORT")
        before = self.session.inspect().value
        if before["patterns"]:
            raise ValueError("FINAL_GARMENT_IMPORT_REQUIRES_EMPTY_SCENE")
        _, options = garment_import_binding(
            self.session.read("runtime_manifest"), profile_id="final.garment"
        )
        self.call(
            "import_api",
            "ImportZpac",
            [str(path), options],
            ("owned_fixture_checkpoint", "empty_scene_observed", "checkpoint_valid"),
        )

    def import_avatar(self, source):
        from ..avatar_import_profile import avatar_import_binding

        self.require("api.import_api.ImportAvatar")
        if self.call("export_api", "GetAvatarCount") != 0:
            raise ValueError("FINAL_AVATAR_IMPORT_REQUIRES_EMPTY_AVATAR_SCENE")
        path = self.source(source)
        _, options = avatar_import_binding(
            self.session.read("runtime_manifest"), profile_id="final.avatar"
        )
        self.call(
            "import_api",
            "ImportAvatar",
            [str(path), options],
            ("owned_fixture_checkpoint", "empty_avatar_scene_observed", "checkpoint_valid"),
        )

    def domain(self, domain, profile, payload, cancel):
        if profile not in self.session.bridge.domain_profiles.get(domain, {}):
            raise ValueError("FINAL_INSTALLED_PROFILE_UNAVAILABLE:" + domain + ":" + profile)
        result = self.context.domain_factories[domain](self.session, profile)(
            payload, cancel=cancel
        )
        self.report.setdefault("domain_results", []).append(
            {"domain": domain, "profile": profile, "result": result}
        )
        if result.get("status") not in {"completed", "ok", "observed_and_restored"}:
            raise ValueError(
                "FINAL_DOMAIN_UNSETTLED:" + str(result.get("reason_code", result.get("status")))
            )
        return result

    def arrange(self, placements):
        if type(placements) is not list or not placements or len(placements) > 32:
            raise ValueError("FINAL_PLACEMENTS_INVALID")
        self.require(
            "api.pattern_api.SetArrangement",
            "api.pattern_api.GetArrangementList",
            "api.pattern_api.GetArrangementOfPattern",
        )
        snapshot = self.session.inspect().value
        catalog = self.call("pattern_api", "GetArrangementList", (), ("scene_observed",))
        seen = set()
        for placement in placements:
            _fields(placement, {"pattern_name", "arrangement_name"}, {"arrangement_index"})
            matches = [
                p
                for p in snapshot["patterns"]
                if p["name"] == placement["pattern_name"] and p["resolution"] == "resolved"
            ]
            if len(matches) != 1 or matches[0]["index"] in seen:
                raise ValueError("FINAL_ARRANGEMENT_TARGET_AMBIGUOUS")
            index = matches[0]["index"]
            catalog_matches = [
                p for p in catalog if p.get("ArrangementName") == placement["arrangement_name"]
            ]
            if len(catalog_matches) != 1:
                raise ValueError(
                    "FINAL_ARRANGEMENT_POINT_UNAVAILABLE:" + placement["arrangement_name"]
                )
            native_index = int(catalog_matches[0]["ArrangementIndex"])
            point = select_arrangement(
                catalog,
                index=placement.get("arrangement_index", native_index),
                name=placement["arrangement_name"],
            )
            self.call(
                "pattern_api",
                "SetArrangement",
                [index, int(point["ArrangementIndex"])],
                ("scene_observed", "target_resolved", "arrangement_point_observed"),
            )
            readback = self.call(
                "pattern_api",
                "GetArrangementOfPattern",
                [index],
                ("scene_observed", "target_resolved"),
            )
            if readback.get("ArrangementName") != point["ArrangementName"]:
                raise ValueError("FINAL_ARRANGEMENT_READBACK_MISMATCH")
            seen.add(index)

    def observe(self, label, recipe_profile=None):
        snapshot = self.session.inspect().value
        panels, geometry = [], []
        created = self.report.get("recipe", {}).get("created")
        selected = {p["native_index"] for p in created} if created else None
        for pattern in snapshot["patterns"]:
            if selected is not None and pattern["index"] not in selected:
                continue
            observed = inspect_pattern_geometry(self.session, pattern["ref"])
            geometry.append(observed)
            self.report["native_results"].extend(observed["native_receipts"])
            outline = observed["geometry"].get("outline")
            if not outline or observed["unit_binding"].get("unit") != "mm":
                raise ValueError("FINAL_PATTERN_DIMENSIONS_UNOBSERVED")
            points = [edge["start_mm"] for edge in outline["edges"]]
            panel = {
                "id": str(pattern["index"]),
                "name": pattern["name"],
                "index": pattern["index"],
                "width_mm": max(p[0] for p in points) - min(p[0] for p in points),
                "height_mm": max(p[1] for p in points) - min(p[1] for p in points),
                "fabric_index": self.call(
                    "fabric_api",
                    "GetFabricIndexForPattern",
                    [pattern["index"]],
                    ("target_resolved",),
                ),
            }
            panel["fabric_request_id"] = self.report["native_results"][-1]["request_id"]
            if "api.pattern_api.GetArrangementOfPattern" in self.session.bridge.bindings:
                arrangement = self.call(
                    "pattern_api",
                    "GetArrangementOfPattern",
                    [pattern["index"]],
                    ("scene_observed", "target_resolved"),
                )
                panel["arrangement"] = arrangement.get("ArrangementName")
                panel["arrangement_request_id"] = self.report["native_results"][-1]["request_id"]
            panels.append(panel)
        value = {
            "panels": panels,
            "avatar_count": self.call("export_api", "GetAvatarCount"),
            "geometry": geometry,
            "snapshot": snapshot,
        }
        value["avatar_request_id"] = self.report["native_results"][-1]["request_id"]
        config = self.session.bridge.domain_profiles.get("recipe", {}).get(recipe_profile, {})
        observer = self.session.bridge.observation_adapters.get(config.get("seam_observer"))
        method = getattr(observer, "observe_seams", observer)
        if callable(method):
            inventory = method(self.session, self.session.inspect())
            inventory.require(
                self.session,
                self.session.instance.key,
                self.session.document_id,
                self.session.topology_epoch,
            )
            count = self.call("pattern_api", "GetSeamlinePairGroupCount", (), ("scene_observed",))
            if type(count) is not int or not 0 <= count <= 1024:
                raise ValueError("FINAL_SEAM_GROUP_COUNT_INVALID")
            groups, group_requests = {}, {}
            for i in range(count):
                groups[
                    self.call("pattern_api", "GetSeamlinePairGroupName", [i], ("target_resolved",))
                ] = i
                group_requests[str(i)] = self.report["native_results"][-1]["request_id"]
            value.update(seam_request_id=inventory.observation_id, group_requests=group_requests)
            value["seams"] = [
                {
                    "first": str(s.first.pattern_index),
                    "second": str(s.second.pattern_index),
                    "id": s.id,
                    "group": groups.get(s.id),
                    "first_endpoint": asdict(s.first),
                    "second_endpoint": asdict(s.second),
                }
                for s in inventory.seams
                if selected is None or {s.first.pattern_index, s.second.pattern_index} <= selected
            ]
        else:
            self.report["unavailable_contracts"].append(
                "NATIVE_SEAM_ENDPOINT_OBSERVER:" + str(recipe_profile)
            )
        self.report["observations"][label] = value
        return value

    def image_recipe(self, payload, cancel):
        from ..adapters.sewing import LengthPolicy
        from ..geometry.model import GeometryTolerance
        from ..pattern_drafts import PatternDraftStore
        from ..workflows.recipes import RecipeRunner, recipe_from_scaled_draft

        store = PatternDraftStore(self.context.state_root / "pattern-drafts")
        scaled = store.load_scaled(payload["draft_id"])
        if store.record(payload["draft_id"])["scaled_sha256"] != payload["scaled_sha256"]:
            raise ValueError("FINAL_IMAGE_PREVIEW_CHANGED")
        recipe = recipe_from_scaled_draft(
            scaled,
            recipe_id=payload["draft_id"],
            length_policy=LengthPolicy(**payload["length_policy"]),
        )
        profile = payload["recipe_profile"]
        config = self.session.bridge.domain_profiles.get("recipe", {}).get(profile)
        if not config:
            raise ValueError("FINAL_INSTALLED_PROFILE_UNAVAILABLE:recipe:" + profile)
        if config.get("unit_evidence_id") is not None:
            from ..geometry_probe import observed_pattern_unit

            unit = observed_pattern_unit(
                self.session.read("runtime_manifest"), self.session.instance
            )
            if (
                config["unit_evidence_id"] != unit["evidence_id"]
                or config["native_unit"] != unit["unit"]
            ):
                raise ValueError("RECIPE_NATIVE_UNIT_EVIDENCE_MISMATCH")
        adapters = self.session.bridge.observation_adapters
        pattern = adapters.get(config.get("pattern_observer"))
        seam = adapters.get(config.get("seam_observer"))
        # Existing typed runner; no legacy commit_pattern_draft dispatcher.
        runner = RecipeRunner(
            self.session,
            native_unit=config["native_unit"],
            observe_pattern=getattr(pattern, "observe_pattern", pattern),
            observe_seams=getattr(seam, "observe_seams", seam),
            sewing_contract=self.session.bridge.sewing_contracts.get(profile),
            mapping_tolerance_mm=config["mapping_tolerance_mm"],
            tolerance=GeometryTolerance(**config.get("tolerance", {})),
            approximation_tolerance_mm=config.get("approximation_tolerance_mm"),
        )
        if cancel():
            raise ValueError("FINAL_CANCEL_AT_BOUNDARY")
        result = runner.run(recipe)
        if result["status"] != "completed":
            raise ValueError("FINAL_IMAGE_RECIPE_UNSETTLED:" + str(result.get("reason_code")))
        self.report["recipe"] = result
        store.mark_committed(payload["draft_id"], result)

    def run(self, profile, payload, cancel):
        required = {
            "final.garment": {"source", "recipe_profile"},
            "final.arrangement": {"placements", "recipe_profile"},
            "final.recipe": {"recipe", "recipe_profile"},
            "final.image": {"draft_id", "scaled_sha256", "recipe_profile", "length_policy"},
            "final.integrated": {"recipe", "recipe_profile", "assignments", "placements"},
            "final.simulation": {"profile_id", "payload", "recipe_profile"},
            "final.animation": {"profile_id", "payload", "recipe_profile"},
            "final.advanced": {"domain"},
        }[profile]
        optional = (
            {"source", "pattern_name", "line_index"}
            if profile == "final.advanced"
            else {"avatar_source", "placements", "recipe", "exports"}
            if profile in {"final.simulation", "final.animation"}
            else {"avatar_source"}
        )
        _fields(payload, required, optional | {"verify_persistence"})
        if type(payload.get("verify_persistence", False)) is not bool:
            raise ValueError("FINAL_SCENARIO_FIELDS_INVALID")
        self.report["scenario_profile"] = profile
        if profile == "final.advanced":
            from ..advanced_primitive_profiles import FAMILIES

            if payload["domain"] not in FAMILIES:
                raise ValueError("FINAL_REVIEWED_RETOPOLOGY_OBSERVER_UNAVAILABLE")
            fields = (
                {"domain", "source", "pattern_name"}
                if payload["domain"] == "graphic"
                else {"domain", "source"}
                if payload["domain"] == "trim"
                else {"domain", "pattern_name"}
            )
            _fields(
                payload,
                fields,
                ({"line_index"} if payload["domain"] == "stitch" else set())
                | {"verify_persistence"},
            )
            self.require(*("api." + name for name in FAMILIES[payload["domain"]]))
        if self.restore_checkpoint is None or not self.session.bridge.job_context:
            raise ValueError("FINAL_BROKER_JOB_AND_RESTORE_SERVICE_REQUIRED")
        grant = self.session.bridge.job_context.get("policy_grant") or {}
        if grant.get("mutation") is not True or not grant.get("fixture_ref"):
            raise ValueError("FINAL_OWNED_FIXTURE_GRANT_REQUIRED")
        if cancel():
            return {"status": "cancelled", "effect_state": "none"}
        with self.session.writer():
            original = self.session.inspect().value
            checkpoint = self.session.checkpoint({"purpose": profile})
            self.report["checkpoint"] = checkpoint
            if checkpoint.get("valid") is not True:
                raise ValueError("FINAL_CHECKPOINT_INVALID")
            # Any raised/unknown mutation is retained for recovery; no unconditional finally
            # restore.
            if profile == "final.garment":
                self.import_garment(payload["source"])
            elif profile == "final.image":
                self.image_recipe(payload, cancel)
            elif profile == "final.recipe":
                self.report["recipe"] = self.domain(
                    "recipe", payload["recipe_profile"], {"recipe": payload["recipe"]}, cancel
                )
            elif profile == "final.integrated":
                from ..pattern_dimension import (
                    CAPABILITY,
                    dimension_fixture_recipe,
                    edit_owned_dimensions,
                )

                self.require(CAPABILITY)
                initial_recipe, dimensions = dimension_fixture_recipe(payload["recipe"])
                self.report["recipe"] = self.domain(
                    "recipe", payload["recipe_profile"], {"recipe": initial_recipe}, cancel
                )
                before = self.observe("created", payload["recipe_profile"])
                for assignment in payload["assignments"]:
                    _fields(assignment, {"pattern_name", "fabric_index"})
                    matches = [
                        p for p in before["panels"] if p["name"] == assignment["pattern_name"]
                    ]
                    if len(matches) != 1 or type(assignment["fabric_index"]) is not int:
                        raise ValueError("FINAL_FABRIC_TARGET_INVALID")
                    # Same scope contract as the live-verified fixture and plan-edit paths:
                    # the third argument 1 is the current colorway, which that scope resolves.
                    self.call(
                        "fabric_api",
                        "AssignFabricToPattern",
                        [assignment["fabric_index"], matches[0]["index"], 1],
                        ("target_resolved", "colorway_scope_resolved"),
                    )
                before = self.observe("before_edit", payload["recipe_profile"])
                self.report["dimension_edit"] = edit_owned_dimensions(
                    self.session,
                    self.report["recipe"]["created"],
                    dimensions,
                    checkpoint,
                    cancel=cancel,
                )
                after_edit = self.observe("after_edit", payload["recipe_profile"])
                old = {p["id"]: p for p in before["panels"]}
                if (
                    set(old) != {p["id"] for p in after_edit["panels"]}
                    or any(
                        p["fabric_index"] != old[p["id"]]["fabric_index"]
                        or p["name"] != old[p["id"]]["name"]
                        or abs(p["width_mm"] - 100) > 0.1
                        or abs(p["height_mm"] - 150) > 0.1
                        for p in after_edit["panels"]
                    )
                    or "seams" not in before
                    or before["seams"] != after_edit.get("seams")
                ):
                    raise ValueError("FINAL_DIMENSION_RELATION_OR_SIZE_MISMATCH")
            if profile in {"final.simulation", "final.animation"} and payload.get("recipe"):
                # A declared garment (patterns + seams) is created through the recipe domain first,
                # so the lifecycle acts on a sewn garment, not only on the fixture's loose panels.
                self.report["recipe"] = self.domain(
                    "recipe", payload["recipe_profile"], {"recipe": payload["recipe"]}, cancel
                )
            if payload.get("avatar_source"):
                self.import_avatar(payload["avatar_source"])
            if profile in {"final.arrangement", "final.integrated"}:
                self.arrange(payload["placements"])
            if profile in {"final.simulation", "final.animation"}:
                if payload.get("placements"):
                    self.arrange(payload["placements"])
                before = self.observe("before_lifecycle", payload["recipe_profile"])
                domain = profile.split(".")[1]
                if profile == "final.simulation" and payload["profile_id"] == "bounded_native":
                    from ..settling_observation import (
                        calibrate_settling,
                        chunk_plan_valid,
                        obj_sampler,
                        observe_settling,
                    )

                    _fields(payload["payload"], {"steps"}, {"chunk_steps"})
                    self.require("api.utility_api.Simulate", "api.export_api.ExportOBJW")
                    binding = self.session.bridge.bindings["api.utility_api.Simulate"]
                    steps, chunk_steps = (
                        payload["payload"]["steps"],
                        payload["payload"].get("chunk_steps"),
                    )
                    if (
                        type(steps) is bool
                        or type(chunk_steps) is bool
                        or not chunk_plan_valid(steps, chunk_steps, binding.get("max_call_steps"))
                        or binding.get("postcondition_adapter") != "fixed_steps_completed"
                        or before["avatar_count"] < 1
                        or not before["panels"]
                        or any(not p.get("arrangement") for p in before["panels"])
                    ):
                        raise ValueError("FINAL_BOUNDED_SIMULATION_PRECONDITIONS_UNOBSERVED")
                    # The solver receipt says steps ran; it never says the cloth moved or came to
                    # rest. The complete garment geometry is sampled through the installed OBJ
                    # export after every chunk (GetClothPositions returns nothing to Python, r40),
                    # and calibrate_settling decides indexing, units and rest tolerance (P04, R01).
                    observer = self.settling_observer()
                    observation = observe_settling(
                        self.session,
                        steps=steps,
                        chunk_steps=chunk_steps,
                        sample=obj_sampler(observer),
                        timeout=120,
                        on_receipt=self.report["native_results"].append,
                        cancel=cancel,
                    )
                    self.report["settling_observations"] = [observation]
                    self.report["settling_exports"] = [
                        record.get("export") for record in observer.records
                    ]
                    if observation["status"] == "cancelled":
                        # Completed chunks stay recorded; the document keeps their effect and is
                        # not restored behind the caller's back.
                        self.report.update(
                            status="cancelled",
                            effect_state="applied",
                            native_started=True,
                            completed_steps=observation["completed_steps"],
                            simulation_native_chunks=observation["chunks"],
                        )
                        return self.report
                    calibration = calibrate_settling(
                        observation,
                        # Native outline readback of every panel the garment export contains (mm).
                        expected_area_mm2=self.outline_area_mm2(),
                    )
                    native = {
                        "status": "completed",
                        "completed_steps": observation["completed_steps"],
                        "attempted_chunks": observation["chunks"],
                        "observations": [observation],
                        "calibration": calibration,
                        "settled": calibration["settling_verified"],
                        "lifecycle_scope": (
                            "bounded Simulate chunks with the garment OBJ geometry sampled after "
                            "each; physical settling only from calibrate_settling"
                        ),
                    }
                    self.report["settling_calibration"] = calibration
                else:
                    native = self.domain(domain, payload["profile_id"], payload["payload"], cancel)
                self.report["lifecycle"] = native
                after = self.observe("after_lifecycle", payload["recipe_profile"])
                self.report["relations_before"] = before.get("seams")
                self.report["relations_after"] = after.get("seams")
                sim = native.get("recording", native).get("simulation", native)
                self.report["completed_steps"] = sim.get("completed_steps")
                self.report["simulation_native_chunks"] = sim.get("attempted_chunks", [])
                self.report["settling_observations"] = sim.get("observations", [])
                if sim.get("settled") is not True:
                    self.report["unavailable_contracts"].append("SIMULATION_SETTLING_NOT_OBSERVED")
                self.report["recording_native_lifecycle"] = native.get("recording", {}).get(
                    "lifecycle", []
                )
                if "export" in native:
                    self.report["export"] = native["export"]
                # R03: artifacts of the simulated/recorded state are exported now, before the
                # checkpoint restore below; an export requested later would read the restored scene.
                exports = payload.get("exports") or []
                if (
                    type(exports) is not list
                    or len(exports) > 8
                    or any(type(e) is not str for e in exports)
                ):
                    raise ValueError("FINAL_LIFECYCLE_EXPORTS_INVALID")
                for export_profile in exports:
                    result = self.domain("export", export_profile, {}, cancel)
                    self.report.setdefault("lifecycle_exports", []).append(
                        {
                            "profile": export_profile,
                            "result": result,
                            "state": "after_lifecycle_before_restore",
                            "lifecycle_observation": (
                                self.report.get("settling_observations") or [{}]
                            )[0].get("evidence_id"),
                        }
                    )
            elif profile == "final.advanced":
                self.advanced(payload, cancel)
            if payload.get("verify_persistence"):
                self.verify_persistence(profile, payload)
            after = self.observe("final", payload.get("recipe_profile"))
            before_panels = {
                p["id"]: p
                for p in self.report["observations"].get("before_edit", {}).get("panels", [])
            }
            for panel in after["panels"]:
                if panel["id"] in before_panels:
                    panel["before_width_mm"] = before_panels[panel["id"]]["width_mm"]
                    panel["before_height_mm"] = before_panels[panel["id"]]["height_mm"]
            self.report["surface_observations"] = {
                k: after[k] for k in ("panels", "seams", "avatar_count") if k in after
            }
            # A public image commit leaves its applied geometry. Qualification
            # import/arrangement journeys restore only their own checkpoint.
            if profile != "final.image":
                self.report["restore"] = self.restore_checkpoint(
                    self.session, checkpoint, after["snapshot"]
                )
                if self.report["restore"].get("valid") is not True:
                    raise ValueError("FINAL_OWNED_CHECKPOINT_RESTORE_FAILED")
            self.report.update(
                status="completed",
                effect_state="applied",
                native_started=True,
                postcondition_state="passed",
                original_snapshot=original,
            )
            return self.report

    PERSISTED_COUNTS = {
        "graphic": ("utility_api", "GetGraphicStyleCount", []),
        "trim": ("utility_api", "GetTrimStyleCount", [False]),
        "stitch": ("utility_api", "GetTopStitchCount", [False]),
    }

    def verify_persistence(self, profile, payload):
        """R04: save the applied state, reopen that file, and read the same facts back.

        The save is the session's own checkpoint (a native ZPRJ plus its fabric catalog) and the
        reopen is the reviewed restore service that imports it under a restore grant. Panels,
        fabrics, arrangement and seam relations must read back unchanged; for an advanced primitive
        its native style count must survive too. The scenario's own checkpoint is restored after.
        """
        recipe_profile = payload.get("recipe_profile")
        before = self.observe("before_persistence", recipe_profile)
        count = (
            self.PERSISTED_COUNTS.get(payload.get("domain"))
            if profile == "final.advanced"
            else None
        )
        if count is not None and f"api.{count[0]}.{count[1]}" not in self.session.bridge.bindings:
            count = None
        count_before = self.call(*count) if count else None
        saved = self.session.checkpoint({"purpose": profile + ":persistence"})
        if saved.get("valid") is not True:
            raise ValueError("FINAL_PERSISTENCE_SAVE_INVALID")
        reopened = self.restore_checkpoint(self.session, saved, before["snapshot"])
        if reopened.get("valid") is not True:
            raise ValueError("FINAL_PERSISTENCE_REOPEN_INVALID")
        after = self.observe("after_reopen", recipe_profile)
        count_after = self.call(*count) if count else None

        def facts(value):
            return (
                {
                    p["name"]: {
                        k: p.get(k)
                        for k in ("width_mm", "height_mm", "fabric_index", "arrangement")
                    }
                    for p in value["panels"]
                },
                sorted((s["first"], s["second"], s.get("id")) for s in value.get("seams") or []),
            )

        mismatches = []
        if facts(before)[0] != facts(after)[0]:
            mismatches.append("PANELS")
        if facts(before)[1] != facts(after)[1]:
            mismatches.append("SEAMS")
        if count and count_before != count_after:
            mismatches.append("ADVANCED_STYLE_COUNT")
        self.report["persistence"] = {
            "saved": {k: saved.get(k) for k in ("path", "sha256", "document_id")},
            "reopen": {k: reopened.get(k) for k in ("valid", "path", "sha256")},
            "style_count": {"before": count_before, "after": count_after} if count else None,
            "mismatches": mismatches,
            "verified": not mismatches,
            "scope": "native save of the applied state, native reopen of that file, same readback",
        }
        if mismatches:
            raise ValueError("FINAL_PERSISTENCE_MISMATCH:" + ",".join(mismatches))

    def outline_area_mm2(self):
        """Sum of the native outline areas of every pattern in the document.

        Closed outlines, mm.
        """
        total = 0.0
        for pattern in self.session.inspect().value["patterns"]:
            observed = inspect_pattern_geometry(self.session, pattern["ref"])
            self.report["native_results"].extend(observed["native_receipts"])
            if observed["unit_binding"].get("unit") != "mm" or not observed["geometry"].get(
                "outline"
            ):
                raise ValueError("FINAL_PATTERN_DIMENSIONS_UNOBSERVED")
            total += abs(observed["geometry"]["outline"]["area_mm2"])
        return total

    def settling_observer(self):
        """The authenticated garment OBJ sampler over the one installed garment OBJ profile."""
        from ..simulation_geometry import NativeObjGeometryObserver

        profiles = self.session.bridge.domain_profiles.get("export", {})
        candidates = [
            pid
            for pid, config in profiles.items()
            if (config.get("profile") or {}).get("format") == "obj"
            and (config.get("profile") or {}).get("options", {}).get("bExportGarment") is True
            and (config.get("profile") or {}).get("options", {}).get("bExportAvatar") is False
            and (config.get("profile") or {}).get("required_level") not in (None, "presence")
        ]
        if len(candidates) != 1 or "export" not in self.context.domain_factories:
            raise ValueError("SETTLING_OBJ_EXPORT_PROFILE_UNAVAILABLE")
        self.report["settling_export_profile"] = candidates[0]
        return NativeObjGeometryObserver(
            self.session,
            self.context.domain_factories["export"](self.session, candidates[0]),
            profile_config=profiles[candidates[0]],
        )

    def advanced(self, payload, cancel):
        from .advanced_scenarios import run_advanced_primitives

        if cancel():
            raise ValueError("FINAL_CANCEL_AT_BOUNDARY")
        run_advanced_primitives(self, payload)


def derive_surface_fields(report, commands, receipts, read_artifact):
    """Recompute host summaries from authenticated original native returns/artifacts.

    The phase association is pinned by the current-run collector. Sizes, fabrics,
    arrangements, seam endpoints and completed steps are never copied from its summary.
    """
    from ..adapters.md2026_geometry import parse_observed_geometry
    from ..geometry.seam_json import parse_seams, parse_shapes
    from ..shared.codec import NativeCodec
    from ..shared.command_v4 import parse_strict_json

    codec = NativeCodec()

    def native(rid, capability, args=None):
        command, receipt = commands[rid], receipts[rid]
        operation = command.request_view["operation"]
        if operation["capability_id"] != capability or (
            args is not None and operation["args"] != args
        ):
            raise ValueError("FINAL_OBSERVATION_COMMAND_MISMATCH")
        outcome = receipt["operation_result"]
        if outcome["api_outcome"] != "success" or outcome["native_started"] is not True:
            raise ValueError("FINAL_OBSERVATION_NOT_NATIVE_SUCCESS")
        return codec.decode(outcome["result"])["native_return"]

    def observation(raw):
        panels = []
        by_index = {p["index"]: p for p in raw["panels"]}
        for item in raw["geometry"]:
            index = item["geometry"]["pattern_index"]
            traces = item["native_receipts"]
            ids = {
                commands[r["request_id"]].request_view["operation"]["function"]: r["request_id"]
                for r in traces
            }
            source = native(
                ids["GetPatternInputInformation"],
                "api.pattern_api.GetPatternInputInformation",
                [index],
            )
            lines = native(ids["GetPatternLineInfo"], "api.pattern_api.GetPatternLineInfo", [index])
            geometry = parse_observed_geometry(
                source, lines, pattern_index=index, expected_name=item["geometry"]["name"]
            )
            pts = [e["start_mm"] for e in geometry["outline"]["edges"]]
            declared = by_index[index]
            panel = {
                "id": str(index),
                "name": geometry["name"],
                "width_mm": max(p[0] for p in pts) - min(p[0] for p in pts),
                "height_mm": max(p[1] for p in pts) - min(p[1] for p in pts),
                "fabric_index": native(
                    declared["fabric_request_id"],
                    "api.fabric_api.GetFabricIndexForPattern",
                    [index],
                ),
            }
            if declared.get("arrangement_request_id"):
                panel["arrangement"] = native(
                    declared["arrangement_request_id"],
                    "api.pattern_api.GetArrangementOfPattern",
                    [index],
                ).get("ArrangementName")
            panels.append(panel)
        value = {
            "panels": panels,
            "avatar_count": native(raw["avatar_request_id"], "api.export_api.GetAvatarCount", []),
        }
        if raw.get("seam_request_id"):
            rid = raw["seam_request_id"]
            command = commands[rid]
            if (
                command.request_view["operation"]["capability_id"]
                != "api.pattern_api.ExportPatternJSON"
            ):
                raise ValueError("FINAL_SEAM_EXPORT_COMMAND_MISMATCH")
            exported = receipts[rid]["artifacts"]
            if len(exported) != 1:
                raise ValueError("FINAL_SEAM_EXPORT_ARTIFACT_AMBIGUOUS")
            data = parse_strict_json(read_artifact(exported[0]))
            shapes = {s.identifier: s for s in parse_shapes(data)}
            names = {p["name"]: p["id"] for p in panels}
            if len(names) != len(panels):
                raise ValueError("FINAL_PATTERN_NAME_AMBIGUOUS")
            groups = {
                native(req, "api.pattern_api.GetSeamlinePairGroupName", [int(i)]): int(i)
                for i, req in raw["group_requests"].items()
            }
            value["seams"] = []
            for seam in parse_seams(data):
                a, b = shapes[seam.first.shape_id], shapes[seam.second.shape_id]
                if a.name in names and b.name in names:
                    value["seams"].append(
                        {
                            "first": names[a.name],
                            "second": names[b.name],
                            "group": groups[seam.name],
                            "id": seam.name,
                            "first_line": seam.first.line_id,
                            "second_line": seam.second.line_id,
                        }
                    )
        return value

    observed = report.get("observations", {})
    actual = observation(observed["final"]) if "final" in observed else {}
    if "before_edit" in observed:
        moves = report.get("dimension_edit", {}).get("moves", [])
        if not moves:
            raise ValueError("FINAL_DIMENSION_MOVE_EVIDENCE_MISSING")
        moved = set()
        for move in moves:
            rid = move["request_id"]
            operation = commands[rid].request_view["operation"]
            value = native(rid, "api.pattern_api.MovePatternPoint")
            outcome = receipts[rid]["operation_result"]
            post = codec.decode(outcome["result"])["postcondition"]
            if (
                value is not None
                or outcome["postcondition_state"] != "passed"
                or outcome["effect_state"] != "applied"
                or post.get("adapter") != "pattern_point_absolute_moved"
                or post.get("invariants_preserved") is not True
                or [post["pattern_index"], post["point_index"], *post["requested"]]
                != operation["args"]
            ):
                raise ValueError("FINAL_DIMENSION_MOVE_READBACK_MISMATCH")
            moved.add(str(post["pattern_index"]))
        before = {p["id"]: p for p in observation(observed["before_edit"])["panels"]}
        after_edit = observation(observed["after_edit"])
        if (
            moved != set(before)
            or "seams" not in after_edit
            or observation(observed["before_edit"]).get("seams") != after_edit["seams"]
            or any(
                p["fabric_index"] != before[p["id"]]["fabric_index"] for p in after_edit["panels"]
            )
        ):
            raise ValueError("FINAL_DIMENSION_RELATION_EVIDENCE_MISMATCH")
        for panel in actual["panels"]:
            if panel["id"] in before:
                panel.update(
                    before_width_mm=before[panel["id"]]["width_mm"],
                    before_height_mm=before[panel["id"]]["height_mm"],
                )
    for phase, key in (
        ("before_lifecycle", "relations_before"),
        ("after_lifecycle", "relations_after"),
    ):
        if phase in observed:
            actual[key] = observation(observed[phase]).get("seams")
    chunks = report.get("simulation_native_chunks", [])
    if chunks:
        from ..adapters.simulation import completed_step_count

        counts = []
        for chunk in chunks:
            rid = chunk["result"]["request_id"]
            native(rid, "api.utility_api.Simulate", [chunk["requested_steps"]])
            counts.append(
                completed_step_count(receipts[rid]["operation_result"], chunk["requested_steps"])
            )
        if all(type(n) is int for n in counts):
            actual["completed_steps"] = sum(counts)
            actual["simulation_states"] = ["started", "stopped"]
    return actual
