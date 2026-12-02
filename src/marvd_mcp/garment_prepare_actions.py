"""Actionable planning diagnostics; these never grant native authority."""

from .shared.codec import digest


def prepare_actions(rows, *, target="garment"):
    result = []
    for original in rows:
        row = dict(original)
        reason = row.get("reason_code", "GARMENT_PREPARATION_FAILED")
        feature = str(row.get("feature", "prepare"))
        owner, action = (
            "implementation",
            'Implement and install the source adapter for this feature; no SDK material is'
            ' required from the user.',
        )
        if reason in {"GARMENT_ASSET_MISSING", "GARMENT_ASSET_SOURCE_HASH_CHANGED"}:
            owner, action = (
                "user_asset",
                "Locate the intended source asset or select its replacement, then prepare again.",
            )
        elif reason == "BUILD_SOURCE_UNQUALIFIED":
            owner, action = (
                "implementation",
                'Measure and qualify this feature on the current host, then install its '
                'exact build/source contract; historical build evidence cannot qualify it.',
            )
        elif (
            reason.startswith("BUILD_SOURCE_IMPLEMENTATION_")
            or reason == "DOMAIN_PROFILE_NOT_INSTALLED"
        ):
            owner, action = (
                "bootstrap",
                'Install the matching server, dispatcher and supported source profile, then '
                'prepare again; an authoring install alone does not configure a v3 '
                'deployment.',
            )
        elif reason in {
            "GARMENT_PROFILE_REQUIRED",
            "GARMENT_PROFILE_UNKNOWN",
            "GARMENT_METRIC_PROFILE_UNGROUNDED",
        }:
            owner, action = (
                "profile_source",
                'Select a supported purpose profile or implement a grounded '
                'material/measurement profile for the requested metric.',
            )
        elif reason in {
            "GARMENT_DRAFT_SEMANTICS_REQUIRED",
            "GARMENT_DRAFT_SCALE_REQUIRED",
            "GARMENT_DRAFT_REVIEW_REQUIRED",
            "GARMENT_SPEC_INVALID",
        }:
            owner, action = (
                "user_semantic",
                'Resolve only the listed design ambiguity in the existing draft handoff, '
                'then prepare again.',
            )
        elif reason in {
            "AVATAR_TARGET_IDENTITY_MISMATCH",
            "GARMENT_AVATAR_TARGET_AMBIGUOUS",
            "GARMENT_AVATAR_TARGET_NOT_FOUND",
            "GARMENT_AVATAR_UNIQUE_TARGET_UNAVAILABLE",
        }:
            owner, action = (
                "user_semantic",
                "Select the intended avatar from the observed catalogue.",
            )
        elif any(
            token in reason
            for token in (
                "BOOTSTRAP",
                "DEPLOYMENT",
                "INSTALLATION",
                "DISPATCHER",
                "BUDGET_CONTROL",
                "BUDGET_ADMISSION",
            )
        ):
            owner, action = (
                "bootstrap",
                'Install or refresh the compatible server and dispatcher using the supported'
                ' bootstrap, then observe again.',
            )
        elif any(
            token in reason
            for token in (
                "BUILD_UNQUALIFIED",
                "HOST_UNSUPPORTED",
                "NATIVE_API_UNAVAILABLE",
                "UNSUPPORTED_BUILD",
            )
        ):
            owner, action = (
                "host",
                'Use a host/build supporting this exact route or qualify a source adapter '
                'for the current host.',
            )
        elif reason in {
            "GARMENT_MEASUREMENT_UNAVAILABLE",
            "GARMENT_AVATAR_CATALOG_OBSERVATION_UNAVAILABLE",
            "GARMENT_PATTERN_CATALOG_OBSERVATION_UNAVAILABLE",
        }:
            owner, action = (
                "automatic_observation",
                'Acquire this measurement from the selected avatar using the installed '
                'measurement source.',
            )
        phase = "prepare"
        for word, selected in (
            ("preserv", "preserve"),
            ("material", "materials"),
            ("grain", "grainline"),
            ("rest", "rest_capture"),
            ("sew", "sew"),
            ("arrang", "arrange"),
            ("simulat", "simulation"),
            ("quality", "simulation_quality"),
            ("export", "export"),
            ("consumer", "consumer_verify"),
            ("pattern", "create"),
        ):
            if word in feature.lower():
                phase = selected
                break
        row.setdefault("target", target)
        row.setdefault("reason_code", reason)
        row.setdefault("resolution_owner", owner)
        row.setdefault("next_action", action)
        row.setdefault("blocking_phase", phase)
        row["action_id"] = (
            "garment-action-"
            + digest(
                {
                    **{
                        key: row[key]
                        for key in ("target", "reason_code", "resolution_owner", "blocking_phase")
                    },
                    "feature": feature,
                }
            )[:24]
        )
        if not any(item["action_id"] == row["action_id"] for item in result):
            result.append(row)
    return result
