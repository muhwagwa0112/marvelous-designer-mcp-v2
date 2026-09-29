"""Pure documentation parsers; no fetching, imports of MD, or runtime probes."""

from .parser import document_blocks, parse_module_blocks, parse_option_fields
from .types import Parameter, Signature, TypeSpec, parse_signature, parse_type

__all__ = [
    "Parameter",
    "Signature",
    "TypeSpec",
    "document_blocks",
    "parse_module_blocks",
    "parse_option_fields",
    "parse_signature",
    "parse_type",
]
