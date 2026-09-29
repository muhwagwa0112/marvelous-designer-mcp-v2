"""Offline: compare an exported MTL's declared values with a real consumer's reading.

No MD session and no mutation: it reads an existing OBJ/MTL pair and measures the
OBJ through the Blender mesh-import consumer.
"""

import argparse
import json
import math
from pathlib import Path

from marvd_mcp.artifacts.formats import inspect_mtl
from marvd_mcp.artifacts.mesh_import_consumer import MeshImportConsumer
from marvd_mcp.artifacts.paths import InspectionLimits
from marvd_mcp.atomic import sha256_file
from marvd_mcp.shared.codec import canonical_bytes


def srgb_to_linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def blender_ns_to_roughness(ns: float) -> float:
    """Observed Blender 4.5 OBJ import mapping for the MTL specular exponent."""
    return 1.0 - math.sqrt(max(0.0, ns) / 1000.0)


def run(args):
    obj = args.obj.resolve(strict=True)
    mtl = args.mtl.resolve(strict=True)
    declared = inspect_mtl(mtl, InspectionLimits()).details['material_values']
    consumer = MeshImportConsumer(
        format='obj',
        executable=str(args.blender),
        executable_sha256=sha256_file(args.blender),
        consumer_id=args.consumer_id,
        evidence_root=args.output_root.resolve() / 'material-evidence',
        import_axes={'forward': 'NEGATIVE_Z', 'up': 'Y'},
        normalize_uv=args.normalize_uv,
    )
    observed = consumer(obj, {})
    if observed['state'] != 'passed':
        raise ValueError('consumer measurement failed: ' + str(observed.get('reason_code')))
    measured = {}
    for mesh in observed['measurements']['meshes']:
        for entry in mesh.get('material_values', []) or []:
            if entry.get('name') and 'base_color' in entry:
                measured[entry['name']] = entry
    rows, problems = [], []
    for name in sorted(declared):
        values = declared[name]
        kd = values.get('KD')
        entry = {'material': name, 'declared_Kd': kd}
        if name not in measured:
            problems.append({'reason': 'material_not_read_by_consumer', 'material': name})
            rows.append(entry)
            continue
        base = measured[name]['base_color'][:3]
        entry.update(
            observed_base_color=base,
            observed_roughness=measured[name].get('roughness'),
            observed_metallic=measured[name].get('metallic'),
        )
        if kd is not None:
            entry['raw_delta'] = [abs(a - b) for a, b in zip(kd, base, strict=False)]
            entry['srgb_linear_expected'] = [srgb_to_linear(channel) for channel in kd]
            entry['srgb_linear_delta'] = [
                abs(a - b) for a, b in zip(entry['srgb_linear_expected'], base, strict=False)
            ]
            entry['matches_raw'] = max(entry['raw_delta']) <= 0.02
            entry['matches_srgb_linear'] = max(entry['srgb_linear_delta']) <= 0.02
        ns = values.get('NS')
        roughness = measured[name].get('roughness')
        if ns is not None and roughness is not None:
            predicted = blender_ns_to_roughness(float(ns))
            entry.update(
                declared_Ns=float(ns),
                predicted_roughness=predicted,
                roughness_delta=abs(predicted - float(roughness)),
                matches_blender_ns_roughness=abs(predicted - float(roughness)) <= 1e-6,
            )
        rows.append(entry)
    uv = [
        {'mesh': mesh['name'], **(mesh.get('uv') or {})}
        for mesh in observed['measurements']['meshes']
    ]
    normalised = all(
        entry.get('uv_min')
        and entry.get('uv_max')
        and min(entry['uv_min']) >= 0
        and max(entry['uv_max']) <= 1
        for entry in uv
        if 'uv_min' in entry
    )
    raw_normalised = all(
        entry.get('uv_raw_min')
        and entry.get('uv_raw_max')
        and min(entry['uv_raw_min']) >= 0
        and max(entry['uv_raw_max']) <= 1
        for entry in uv
        if 'uv_raw_min' in entry
    )
    result = {
        'kind': 'declared_vs_consumer_material_values',
        'obj': str(obj),
        'obj_sha256': sha256_file(obj),
        'mtl': str(mtl),
        'mtl_sha256': sha256_file(mtl),
        'consumer_version': observed.get('consumer_version'),
        'consumer_id': args.consumer_id,
        'materials': rows,
        'problems': problems,
        'uv_summaries': uv,
        'uv_within_unit_range': normalised,
        'uv_raw_within_unit_range': raw_normalised,
        'uv_normalize_requested': args.normalize_uv,
        'scope': (
            'Kd/base-color and the observed Blender Ns->roughness mapping; metallic recorded only'
        ),
        'limitations': [
            'this fixture declares white Kd for every material, so no colour '
            'transform could be discriminated',
            'metallic has no MTL source field and is reported without assertion',
        ],
    }
    args.output_root.resolve().mkdir(parents=True, exist_ok=True)
    target = args.output_root.resolve() / 'material-value-comparison.json'
    target.write_bytes(canonical_bytes(result))
    print(
        json.dumps(
            {
                'materials': len(rows),
                'problems': problems,
                'matches_raw': [row.get('matches_raw') for row in rows],
                'matches_srgb_linear': [row.get('matches_srgb_linear') for row in rows],
            },
            indent=1,
        )
    )
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--obj', type=Path, required=True)
    parser.add_argument('--mtl', type=Path, required=True)
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--consumer-id', default='blender-4.5-obj-material-consumer')
    parser.add_argument('--normalize-uv', action='store_true')
    parser.add_argument(
        '--blender',
        type=Path,
        default=Path('C:/Program Files/Blender Foundation/Blender 4.5/blender.exe'),
    )
    run(parser.parse_args())
