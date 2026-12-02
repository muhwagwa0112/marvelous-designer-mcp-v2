"""Pure decoder of actual Blender material node/file observations."""

import hashlib
from pathlib import Path

from marvd_mcp.artifacts.paths import checked_path


def require(value, reason):
    if not value:
        raise ValueError(reason)


def decode_material_evidence(rows, config, *, approved_roots):
    require(
        type(rows) is list and len({r["slot"] for r in rows}) == len(rows),
        "OUTPUT_MATERIAL_SLOT_AMBIGUOUS",
    )
    textures = []
    receipts = []
    channels = {
        "Base Color": "albedo",
        "Roughness": "roughness",
        "Metallic": "metalness",
        "Alpha": "opacity",
    }
    for material in rows:
        nodes = {node["id"]: node for node in material["nodes"]}
        for link in material["links"]:
            destination = nodes[link["to_node"]]
            if destination["type"] != "BSDF_PRINCIPLED":
                continue
            channel = channels.get(link["to_socket"])
            source = nodes[link["from_node"]]
            tangent = None
            if link["to_socket"] == "Normal" and source["type"] == "NORMAL_MAP":
                require(source.get("space") == "TANGENT", "OUTPUT_NORMAL_MAP_SPACE_UNSUPPORTED")
                inputs = [
                    texture_link
                    for texture_link in material["links"]
                    if texture_link["to_node"] == source["id"]
                    and texture_link["to_socket"] == "Color"
                ]
                require(len(inputs) == 1, "OUTPUT_NORMAL_MAP_INPUT_AMBIGUOUS")
                source = nodes[inputs[0]["from_node"]]
                channel = "normal"
                require(config["normal_validation_receipts"], "OUTPUT_NORMAL_CONVENTION_UNMEASURED")
                tangent = config["normal_tangent_convention"]
            if channel is None:
                continue
            component = None
            if source["type"] != "TEX_IMAGE":
                # Packed roughness/metalness channels are accepted only for a
                # measured literal node/socket map, with no arbitrary shader
                # evaluation or configuration supplied callable.
                templates = config.get("packed_channels", [])
                matched = [
                    row
                    for row in templates
                    if row["node_type"] == source["type"]
                    and row["output_socket"] == link["from_socket"]
                    and row["channel"] == channel
                ]
                require(
                    len(matched) == 1 and matched[0]["validation_receipts"],
                    "OUTPUT_TEXTURE_SHADER_CHAIN_UNSUPPORTED",
                )
                template = matched[0]
                incoming = [
                    row
                    for row in material["links"]
                    if row["to_node"] == source["id"]
                    and row["to_socket"] == template["input_socket"]
                ]
                require(len(incoming) == 1, "OUTPUT_PACKED_TEXTURE_INPUT_AMBIGUOUS")
                source = nodes[incoming[0]["from_node"]]
                component = template["component"]
                require(
                    component in {"R", "G", "B", "A"}, "OUTPUT_PACKED_TEXTURE_COMPONENT_INVALID"
                )
            require(
                source["type"] == "TEX_IMAGE" and source.get("image"),
                "OUTPUT_TEXTURE_SHADER_CHAIN_UNSUPPORTED",
            )
            image = source["image"]
            require(
                image["color_space"] in config["color_spaces"],
                "OUTPUT_TEXTURE_COLOR_SPACE_UNQUALIFIED",
            )
            color = config["color_spaces"][image["color_space"]]
            if image["kind"] == "file":
                path = checked_path(Path(image["path"]), tuple(Path(p) for p in approved_roots))
                require(
                    hashlib.sha256(path.read_bytes()).hexdigest() == image["sha256"],
                    "OUTPUT_TEXTURE_FILE_CHANGED",
                )
                record = {"path": str(path), "sha256": image["sha256"]}
            else:
                require(
                    image["kind"] == "embedded" and image.get("sha256"),
                    "OUTPUT_TEXTURE_ENCODING_UNSUPPORTED",
                )
                container = image["container"]
                path = checked_path(Path(container["path"]), tuple(Path(p) for p in approved_roots))
                require(
                    hashlib.sha256(path.read_bytes()).hexdigest() == container["sha256"],
                    "OUTPUT_TEXTURE_CONTAINER_CHANGED",
                )
                record = {
                    "path": str(path),
                    "sha256": container["sha256"],
                    "embedded_image_sha256": image["sha256"],
                }
            textures.append(
                {
                    **record,
                    "slot": material["slot"],
                    "channel": channel,
                    "color_space": color,
                    "tangent_convention": tangent,
                    **({"packed_component": component} if component is not None else {}),
                }
            )
            receipts.append({"shader_slot": material["slot"], "actual_image": image})
    return {"slots": [r["slot"] for r in rows], "textures": textures, "receipts": receipts}
