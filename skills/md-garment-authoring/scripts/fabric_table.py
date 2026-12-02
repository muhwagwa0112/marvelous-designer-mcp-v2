"""Physics table of every .zfab preset in a folder (Markdown), using make_zfab's robust reader.

    python fabric_table.py ["C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric"] > table.md

Columns are the first property block of each file (MD files carry up to three blocks;
make_zfab edits all of them). Units: bending/stretch are MD's internal constants (the UI
slider maps onto them non-linearly), density g/m^2 (file stores g/mm^2), thickness mm.
"""

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_zfab as mz  # noqa: E402

COLUMNS = [
    ('bend weft', 'fBuK_v2', 'fBuK'),
    ('bend warp', 'fBvK_v2', 'fBvK'),
    ('bend bias', 'fBLeftShearK_v2', 'fBhK'),
    ('stretch weft', 'fSuK', None),
    ('stretch warp', 'fSvK', None),
    ('shear', 'fLeftShearK_v2', 'fLeftShearK'),
    ('buckling ratio', 'fBuLR', None),
    ('buckling stiff', 'fBucklingStiffnessU', None),
    ('density g/m2', 'fDensity', None),
    ('thick mm', 'fThickness', None),
    ('friction', 'fFriction', None),
    ('damping', 'fIDS', None),
]


def first(data, key):
    pos = mz._positions(data, key)
    return struct.unpack('<f', data[pos[0] : pos[0] + 4])[0] if pos else None


def row(path):
    _, z, fab = mz._fab(path)
    data = z.read(fab)
    vals = []
    for _, key, fallback in COLUMNS:
        v = first(data, key)
        if v is None and fallback:
            v = first(data, fallback)
        if key == 'fDensity' and v is not None:
            v *= 1e6
        vals.append(v)
    return vals


def fmt(v):
    if v is None:
        return '-'
    if abs(v) >= 1000:
        return f'{v:,.0f}'
    if abs(v) >= 10:
        return f'{v:.0f}'
    return f'{v:.3g}'


def main():
    folder = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else 'C:/Users/Public/Documents/MarvelousDesigner/New Assets/Fabric'
    )
    print('| preset | ' + ' | '.join(c[0] for c in COLUMNS) + ' |')
    print('|---' * (len(COLUMNS) + 1) + '|')
    for p in sorted(folder.glob('*.zfab')):
        try:
            vals = row(p)
        except Exception as e:  # noqa: BLE001 - report and continue
            print(f'| {p.stem} | unreadable: {e} |')
            continue
        print(f'| {p.stem} | ' + ' | '.join(fmt(v) for v in vals) + ' |')


if __name__ == '__main__':
    main()
