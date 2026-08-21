from __future__ import annotations

from marvd_mcp.verification import empty_call_signature, signature_parameters


def test_empty_call_signature_parser():
    assert empty_call_signature("GetPatternCount() -> int", "GetPatternCount")
    assert not empty_call_signature("GetPatternIndex(arg0: str) -> int", "GetPatternIndex")
    assert not empty_call_signature(
        "GetThing(arg0: Tuple[float, float]) -> int",
        "GetThing",
    )


def test_signature_parameter_parser_handles_nested_containers():
    assert signature_parameters(
        "GetThing(arg0: int, arg1: List[Tuple[float, float]], arg2: bool = True) -> str",
        "GetThing",
    ) == [("arg0", "int"), ("arg1", "List[Tuple[float, float]]"), ("arg2", "bool")]
    assert signature_parameters("GetThing(*args, **kwargs)", "GetThing") is None
