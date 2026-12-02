"""Exact whole-scene pattern exchange APIs; no format or preservation adapter."""

SCENE_REPLACING_PATTERN_APIS = frozenset(
    {
        "ImportPatternJSON",
        "ImportPatternCPX",
        "ConvertPatternJSONToCPX",
    }
)
SCENE_REPLACEMENT_NOTICE = (
    "Raw entire-scene pattern replacement resets current 3D state; complete material, "
    "fold and unrelated-garment preservation is unavailable. Boolean return alone leaves "
    "the effect unverified; prior native bindings cannot be reused. JSON-to-CPX conversion "
    "also replaces the current scene while writing its output. CPX is binary and is not "
    "supported by the Pattern JSON preservation parser."
)


def is_scene_replacing_pattern_api(module, function):
    return (
        module == "pattern_api"
        and type(function) is str
        and function in SCENE_REPLACING_PATTERN_APIS
    )


def raw_exchange_paths(function, args, kwargs):
    """Bind only literal native paths; reject preservation/options/control additions."""
    arity = 2 if function == "ConvertPatternJSONToCPX" else 1
    named = ("_jsonPath", "_cpxPath") if arity == 2 else ("_path",)
    if args:
        if len(args) != arity or kwargs:
            raise ValueError(
                'RAW_PATTERN_EXCHANGE_ONLY: accepts only the exact native file paths; '
                'preservation requires a trusted complete restoration adapter'
            )
        return tuple(args)
    if set(kwargs) == set(named):
        return tuple(kwargs[key] for key in named)
    generic = tuple(f"arg{i}" for i in range(arity))
    if set(kwargs) == set(generic):
        return tuple(kwargs[key] for key in generic)
    raise ValueError(
        'RAW_PATTERN_EXCHANGE_ONLY: accepts only the exact native file paths; '
        'preservation requires a trusted complete restoration adapter'
    )
