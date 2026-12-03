"""Read the measured straight, single-span subset of MD 2026.1.263 CPX 99.5."""

import math
import struct
import zlib
from uuid import UUID


def _require(condition):
    if not condition:
        raise ValueError("SEAM_CPX_UNSUPPORTED_OR_INVALID")


def _varint(data, pos):
    value = 0
    for shift in range(0, 64, 7):
        _require(pos < len(data))
        part = data[pos]
        pos += 1
        value |= (part & 127) << shift
        if not part & 128:
            return value, pos
    raise ValueError("SEAM_CPX_VARINT_INVALID")


def _fields(data, allowed):
    pos = 0
    result = {}
    while pos < len(data):
        tag, pos = _varint(data, pos)
        key, wire = tag >> 3, tag & 7
        _require(key in allowed and allowed[key] == wire)
        if wire == 0:
            value, pos = _varint(data, pos)
        else:
            size = 4
            if wire == 2:
                size, pos = _varint(data, pos)
            _require(pos + size <= len(data))
            value = data[pos : pos + size]
            pos += size
            if wire == 5:
                value = struct.unpack("<f", value)[0]
                _require(math.isfinite(value))
        entries = result.setdefault(key, [])
        _require(len(entries) < 16_384)
        entries.append(value)
    return result


def _one(message, key):
    entries = message.get(key, [])
    _require(len(entries) == 1)
    return entries[0]


def _opt_float(message, key):
    """Protobuf3 omits scalar default 0.0 on the wire; reject duplicate entries."""
    entries = message.get(key, [])
    _require(len(entries) <= 1)
    return entries[0] if entries else 0.0


def _uuid(data):
    value = data.decode("ascii")
    _require(str(UUID(value)) == value)
    return value


def _point(data):
    point = _fields(data, {1: 2, 2: 0, 4: 2})
    _uuid(_one(point, 1))
    _require(_one(point, 2) == 1)
    pos = _fields(_one(point, 4), {1: 5, 2: 5})
    return {
        "PointType": "Straight",
        "Position": {"x": _opt_float(pos, 1), "y": _opt_float(pos, 2)},
    }


def _shape(data):
    pattern = _fields(data, {1: 2, 2: 2, 4: 0, 5: 0, 6: 2, 8: 2, 10: 2, 16: 2, 19: 2})
    outline = _fields(_one(pattern, 10), {2: 2})
    lines = []
    lengths = []
    for entry in outline.get(2, []):
        line = _fields(entry, {1: 2, 2: 2})
        points = [_point(p) for p in line.get(2, [])]
        _require(len(points) == 2)
        a, b = [p["Position"] for p in points]
        length = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
        _require(0 < length <= 1e9)
        lengths.append(length)
        lines.append({"ID": _uuid(_one(line, 1)), "PointList": points})
    _require(3 <= len(lines) <= 256 and len({line["ID"] for line in lines}) == len(lines))
    for i, line in enumerate(lines):
        _require(line["PointList"][1] == lines[(i + 1) % len(lines)]["PointList"][0])
    return {
        "ID": _uuid(_one(pattern, 1)),
        "Name": _one(pattern, 2).decode("utf-8"),
        "ShapeInfo": {"LineList": lines},
    }, lengths


def _end(data, patterns):
    end = _fields(data, {1: 2, 2: 5, 3: 5, 4: 0})
    shape = _uuid(_one(end, 1))
    _require(shape in patterns)
    start, finish = _opt_float(end, 2), _opt_float(end, 3)
    _require(0 <= start <= 1 and 0 <= finish <= 1 and start != finish)
    _require(end.get(4, []) in ([], [1]))
    forward = end.get(4) == [1]
    _require(forward == (finish > start))
    pattern, lengths = patterns[shape]
    total = math.fsum(lengths)
    previous = 0.0
    matching = []
    for line, length in zip(pattern["ShapeInfo"]["LineList"], lengths, strict=True):
        following = previous + length
        # Only complete, single straight edges have independent calibration.
        if (
            abs(min(start, finish) - previous / total) < 1e-7
            and abs(max(start, finish) - following / total) < 1e-7
        ):
            matching.append(line["ID"])
        previous = following
    _require(len(matching) == 1)
    return {
        "ShapeID": shape,
        "LineID": matching[0],
        "Direction": forward,
        "LengthParam": {"fStart": start, "fEnd": finish},
    }


def decode_cpx(raw):
    _require(24 <= len(raw) <= 4 * 1024 * 1024)
    magic, major, minor, flags, size, crc = struct.unpack_from("<4sHHIQI", raw)
    data = raw[24:]
    _require(magic == b"CPX_" and (major, minor) in {(1, 5), (99, 5)} and flags == 0)
    _require(size == len(data) and zlib.crc32(data) == crc)
    top = _fields(data, {1: 0, 2: 0, 3: 2, 4: 2, 10: 2, 12: 2, 13: 2, 14: 2, 15: 2})
    _require((_one(top, 1), _one(top, 2), _one(top, 4)) == (major, minor, b"mm"))
    creator = _fields(_one(top, 3), {1: 2, 2: 2, 3: 2})
    _require(_one(creator, 2) == b"CLO Virtual Fashion" and _one(creator, 3) == b"2026.1.263")
    patterns = {}
    for data in top.get(12, []):
        pattern, lengths = _shape(data)
        _require(pattern["ID"] not in patterns)
        patterns[pattern["ID"]] = (pattern, lengths)
    _require(0 < len(patterns) <= 64)
    seams = []
    for data in top.get(15, []):
        seam = _fields(data, {1: 2, 3: 2, 4: 2})
        _require(_fields(_one(seam, 3), {1: 0, 2: 0}) == {1: [180], 2: [5]})
        pair = _fields(_one(seam, 4), {1: 2, 2: 2})
        a, b = (_end(_one(pair, i), patterns) for i in (1, 2))
        seams.append({"Name": _one(seam, 1).decode(), "PairList": [{"First": a, "Second": b}]})
    return {
        "Unit": "mm",
        "PatternList": [row[0] for row in patterns.values()],
        "SeamLinePairGroupList": seams,
    }
