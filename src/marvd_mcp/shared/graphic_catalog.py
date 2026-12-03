"""Indexed Object Browser catalogs and explicit, versioned graphic face semantics."""

from .codec import loads

# Observed in MD 2026.1.149 and re-verified on 2026.1.219 (graphics placed with raw 0/1/2,
# rendered from the front and back standard views); older documentation uses a different
# enum order. Each key names the build it was verified on and is only honoured there.
# Raw native integers are never translated through this table.
GRAPHIC_FACE_MAPPINGS = {
    "MD2026.1.149": {"both": 0, "front": 1, "back": 2},
    "MD2026.1.219": {"both": 0, "front": 1, "back": 2},
    "MD2026.1.263": {"both": 0, "front": 1, "back": 2},
}


def mapping_build(mapping):
    """(major, minor, patch) named by a mapping key such as "MD2026.1.219"."""
    parts = mapping[2:].split(".") if type(mapping) is str and mapping.startswith("MD") else []
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError("GRAPHIC_FACE_REQUIRES_RAW_ENUM_OR_EXPLICIT_VERSIONED_MAPPING")
    return tuple(int(part) for part in parts)


def graphic_face(value, mapping=None):
    if type(value) is int and value in (0, 1, 2):
        return value
    if type(value) is str and type(mapping) is str:
        faces = GRAPHIC_FACE_MAPPINGS.get(mapping, {})
        if value in faces:
            return faces[value]
    raise ValueError("GRAPHIC_FACE_REQUIRES_RAW_ENUM_OR_EXPLICIT_VERSIONED_MAPPING")


def parse_style_catalog(value):
    """Read native [{Index, Name}] JSON; list positions are not style indices."""
    if type(value) is not str:
        raise ValueError("STYLE_CATALOG_JSON_REQUIRED")
    rows = loads(value)
    if type(rows) is not list or len(rows) > 16383:
        raise ValueError("STYLE_CATALOG_INVALID")
    catalog = {}
    for row in rows:
        if type(row) is not dict:
            raise ValueError("STYLE_CATALOG_ENTRY_INVALID")
        index, name = row.get("Index"), row.get("Name")
        if (
            type(index) is not int
            or not 0 <= index <= 16383
            or type(name) is not str
            or not name
            or "\x00" in name
            or index in catalog
        ):
            raise ValueError("STYLE_CATALOG_ENTRY_INVALID_OR_DUPLICATE_INDEX")
        catalog[index] = name
    return catalog


def catalog_addition(before, after):
    """Accept one new indexed entry only if all existing identities survived."""
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    renamed = sorted(i for i in before.keys() & after.keys() if before[i] != after[i])
    unambiguous = len(added) == 1 and not removed and not renamed
    index = added[0] if unambiguous else None
    return {
        "style_index": index,
        "style_name": after[index] if index is not None else None,
        "added_indices": added,
        "removed_indices": removed,
        "renamed_indices": renamed,
        "ambiguous": before != after and not unambiguous,
        "matched": unambiguous,
    }


def graphic_json_status(value):
    """Unknown/malformed JSON is not success, even when the string is nonempty."""
    if type(value) is not str:
        return None
    try:
        result = loads(value)
    except ValueError:
        return None
    if type(result) is not dict or type(result.get("status")) is not str:
        return None
    return result["status"]
