"""Caller adapter for reviewed frame getters requiring a fresh scene observation."""


def call_with_frame_observation(session, operation, *, timeout, observed_preconditions=()):
    capability = operation["capability_id"]
    shared = {
        "api.utility_api." + name
        for name in ("GetStartAnimationFrame", "GetEndAnimationFrame", "GetCurrentAnimationFrame")
    }
    binding = session.bridge.bindings.get(capability, {})
    if capability in shared and "scene_observed" in binding.get("preconditions", []):
        with session.writer():
            # Failure must stop dispatch; caller-supplied labels are not observation.
            session.inspect()
            preconditions = tuple(dict.fromkeys((*observed_preconditions, "scene_observed")))
            return session.call(operation, timeout=timeout, observed_preconditions=preconditions)
    return session.call(operation, timeout=timeout, observed_preconditions=observed_preconditions)
