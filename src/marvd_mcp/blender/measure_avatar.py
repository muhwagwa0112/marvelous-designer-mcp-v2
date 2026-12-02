"""Explicit avatar measurement: blender -b -P measure_avatar.py -- mesh.obj out.json request.json.

request declares avatar_ref, face_indices, coordinate_provenance, export receipt,
and named measurements using landmarks or declared template height fractions.
"""

import json
import sys
from pathlib import Path

checkout = Path(__file__).resolve().parents[2]
if checkout.is_dir():
    sys.path.insert(0, str(checkout))


def main(args):
    from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
    from marvd_mcp.garment_quality import evaluate_avatar_measurements

    if len(args) < 3:
        raise ValueError('AVATAR_TARGET_UNITS_AND_MEASUREMENT_REQUEST_REQUIRED')
    request = json.loads(Path(args[2]).read_text(encoding='utf-8'))
    geometry = read_obj_geometry(args[0])
    if (
        not request.get('avatar_ref')
        or not request.get('source_receipts')
        or request.get('avatar_only_export_verified') is not True
    ):
        raise ValueError('AVATAR_EXPORT_IDENTITY_UNVERIFIED')
    selected = request.get('face_indices')
    if not isinstance(selected, list) or not selected:
        raise ValueError('EXPLICIT_AVATAR_FACE_SELECTION_REQUIRED')
    if any(type(i) is not int or not 0 <= i < len(geometry['faces']) for i in selected):
        raise ValueError('AVATAR_FACE_SELECTION_INVALID')
    used = sorted({v for i in selected for v in geometry['faces'][i]})
    remap = {v: i for i, v in enumerate(used)}
    mesh = {
        'target_id': request['avatar_ref'],
        'vertices': [geometry['vertices'][v] for v in used],
        'faces': [[remap[v] for v in geometry['faces'][i]] for i in selected],
    }
    report = evaluate_avatar_measurements(mesh, request)
    report['artifact'] = geometry['artifact']
    Path(args[1]).write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    print('MEASURED', request['avatar_ref'], 'missing', report['missing_measurements'])
    return report


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1 :])
