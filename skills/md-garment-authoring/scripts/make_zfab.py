"""Derive a custom .zfab from an MD preset by scaling its physical properties.

The .fab inside a .zfab stores named fields followed by little-endian float32 values
(e.g. b'fThickness' + f32). The MD API has no setter for fabric physics, so stiff
materials (boot leather, rigid soles) are produced as new .zfab files and loaded with
fabric_api.AddFabric. Values are rewritten in place, so the file layout is unchanged.

python make_zfab.py <preset.zfab> <out.zfab> bend=40 stretch=2 thickness=2.0 buckling=1.0
"""
import re
import struct
import sys
import zipfile
from pathlib import Path

BEND = ('fBuK', 'fBvK', 'fBhK', 'fBuK_v2', 'fBvK_v2', 'fBLeftShearK', 'fBLeftShearK_v2', 'fBRightShearK_v2')
STRETCH = ('fSuK', 'fSvK', 'fHK', 'fLeftShearK', 'fLeftShearK_v2', 'fRightShearK_v2')


def edit(data: bytes, scale: dict, absolute: dict) -> bytes:
    out = bytearray(data)
    for key in list(scale) + list(absolute):
        for m in re.finditer(re.escape(key.encode()) + rb'(?![A-Za-z_0-9])', data):
            value = struct.unpack('<f', data[m.end():m.end() + 4])[0]
            new = absolute[key] if key in absolute else value * scale[key]
            out[m.end():m.end() + 4] = struct.pack('<f', new)
    return bytes(out)


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    opts = dict(a.split('=') for a in sys.argv[3:])
    scale = {k: float(opts.get('bend', 1)) for k in BEND}
    scale.update({k: float(opts.get('stretch', 1)) for k in STRETCH})
    absolute = {}
    if 'thickness' in opts:
        absolute['fThickness'] = float(opts['thickness'])
    if 'buckling' in opts:
        for k in ('fBucklingStiffnessU', 'fBucklingStiffnessV', 'fBucklingStiffnessH', 'fBucklingStiffnessLeftShear'):
            absolute[k] = float(opts['buckling'])
    raw = src.read_bytes()
    prefix = raw[:raw.find(b'PK\x03\x04')]            # MD prepends a header before the zip
    zin = zipfile.ZipFile(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, 'wb') as fh:
        fh.write(prefix)
        with zipfile.ZipFile(fh, 'w', zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename.endswith('.fab'):
                    data = edit(data, scale, absolute)
                zout.writestr(info, data)
    print('WROTE', dst, {k: v for k, v in opts.items()})


if __name__ == '__main__':
    main()
