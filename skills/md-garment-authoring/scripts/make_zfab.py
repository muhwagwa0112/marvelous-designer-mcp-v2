"""Make custom MD fabrics (.zfab) by editing the physical properties inside a preset.

The MD API has no setters for fabric physics, so stiff materials (boot leather, rigid soles,
interfacing) are produced as new .zfab files and loaded with fabric_api.AddFabric.

Layout (measured, MD 2026.1): the .fab inside the zip is a flat run of `name` + float32
records with NO separator or length prefix, e.g. b'fBhK' 3de93043 b'fBuK_v2' 770fbe42 ...
The byte after a name is the first byte of its float and is often an ASCII letter, so a
regex such as rb'fBuK(?![A-Za-z])' silently misses keys (an earlier version of this tool did,
which left V2 presets' *_v2 bending keys unscaled). This version matches exact known names,
longest first, and refuses to write if a requested key is not found.

    python make_zfab.py info <preset.zfab>                       # list physics values
    python make_zfab.py scale <preset.zfab> <out.zfab> bend=40 stretch=2 thickness=1.5 buckling=0.2 density=2
    python make_zfab.py blend <soft.zfab> <stiff.zfab> <out.zfab> # physics of stiff, look of soft

Keys (V2 presets carry both v1 and *_v2 sets; MD reads the *_v2 ones for V2 fabrics):
  bending  fBuK fBvK fBhK fBLeftShearK (+_v2) fBRightShearK_v2
  stretch  fSuK fSvK fHK fLeftShearK (+_v2) fRightShearK_v2
  buckling fBucklingStiffnessU/V/H/LeftShear (0..1)  ratio=: fBuLR/fBvLR/fBhLR/fBLeftShearLR
           (buckling ratio, 0.3 in every preset; lower = resists folding, crisper volumes)
  other    fThickness (mm) fDensity (g/mm^2) fFriction fIDS (internal damping)
"""

import struct
import sys
import zipfile
from pathlib import Path

BEND = (
    'fBuK',
    'fBvK',
    'fBhK',
    'fBLeftShearK',
    'fBuK_v2',
    'fBvK_v2',
    'fBLeftShearK_v2',
    'fBRightShearK_v2',
)
STRETCH = ('fSuK', 'fSvK', 'fHK', 'fLeftShearK', 'fLeftShearK_v2', 'fRightShearK_v2')
BUCKLING = (
    'fBucklingStiffnessU',
    'fBucklingStiffnessV',
    'fBucklingStiffnessH',
    'fBucklingStiffnessLeftShear',
)
BUCKLING_RATIO = ('fBuLR', 'fBvLR', 'fBhLR', 'fBLeftShearLR')  # 0.3 in every preset
OTHER = ('fThickness', 'fDensity', 'fFriction', 'fIDS')
PHYSICS = BEND + STRETCH + BUCKLING + BUCKLING_RATIO + OTHER


def _positions(data: bytes, key: str):
    """Offsets of the float that follows `key`, skipping places where a longer known key starts."""
    k = key.encode()
    longer = [o.encode() for o in PHYSICS if o != key and o.startswith(key)]
    out, i = [], data.find(k)
    while i != -1:
        if not any(data.startswith(lk, i) for lk in longer):
            out.append(i + len(k))
        i = data.find(k, i + 1)
    return out


def read(data: bytes) -> dict:
    vals = {}
    for key in PHYSICS:
        pos = _positions(data, key)
        if pos:
            vals[key] = struct.unpack('<f', data[pos[0] : pos[0] + 4])[0]
    return vals


def edit(data: bytes, values: dict) -> bytes:
    out = bytearray(data)
    for key, value in values.items():
        pos = _positions(data, key)
        if not pos:
            raise KeyError(f'{key} not present in this fabric')
        for p in pos:
            out[p : p + 4] = struct.pack('<f', value)
    return bytes(out)


def _fab(path):
    raw = Path(path).read_bytes()
    zin = zipfile.ZipFile(path)
    name = next(n for n in zin.namelist() if n.endswith('.fab'))
    return raw[: raw.find(b'PK\x03\x04')], zin, name


def write(src, dst, values):
    prefix, zin, fab = _fab(src)  # MD prepends a header before the zip; keep it
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, 'wb') as fh:
        fh.write(prefix)
        with zipfile.ZipFile(fh, 'w', zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == fab:
                    data = edit(data, values)
                zout.writestr(info, data)
    _, z2, f2 = _fab(dst)
    return read(z2.read(f2))


def scaled_values(src, opts):
    _, zin, fab = _fab(src)
    cur = read(zin.read(fab))
    vals = {}
    for group, keys in (('bend', BEND), ('stretch', STRETCH)):
        if group in opts:
            vals.update({k: cur[k] * float(opts[group]) for k in keys if k in cur})
    if 'buckling' in opts:
        vals.update({k: float(opts['buckling']) for k in BUCKLING if k in cur})
    if 'ratio' in opts:
        vals.update({k: float(opts['ratio']) for k in BUCKLING_RATIO if k in cur})
    if 'thickness' in opts:
        vals['fThickness'] = float(opts['thickness'])
    if 'density' in opts:
        vals['fDensity'] = cur['fDensity'] * float(opts['density'])
    if 'damping' in opts:
        vals['fIDS'] = float(opts['damping'])
    return vals


def main():
    cmd = sys.argv[1]
    if cmd == 'info':
        _, zin, fab = _fab(sys.argv[2])
        for k, v in read(zin.read(fab)).items():
            print(f'{k:30s} {v:14.6g}')
    elif cmd == 'scale':
        src, dst = sys.argv[2], sys.argv[3]
        opts = dict(a.split('=') for a in sys.argv[4:])
        print('WROTE', dst, write(src, dst, scaled_values(src, opts)))
    elif cmd == 'blend':
        soft, stiff, dst = sys.argv[2:5]
        _, zin, fab = _fab(stiff)
        values = read(zin.read(fab))
        _, zsoft, fsoft = _fab(soft)
        present = read(zsoft.read(fsoft))
        print('WROTE', dst, write(soft, dst, {k: v for k, v in values.items() if k in present}))
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
