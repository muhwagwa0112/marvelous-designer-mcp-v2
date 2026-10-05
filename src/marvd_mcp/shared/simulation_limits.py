"""Small native calls keep long draping work observable between solver calls."""

MAX_NATIVE_SIMULATION_STEPS = 10


def simulation_steps(args, kwargs):
    if len(args) == 1 and not kwargs:
        steps = args[0]
    elif not args and set(kwargs) == {"arg0"}:
        steps = kwargs["arg0"]
    else:
        raise ValueError("SIMULATION_STEP_ARGUMENT_REQUIRED")
    if type(steps) is not int or not 1 <= steps <= MAX_NATIVE_SIMULATION_STEPS:
        raise ValueError("SIMULATION_BATCH_REQUIRED: use md_simulation_run for more than 10 steps")
    return steps
