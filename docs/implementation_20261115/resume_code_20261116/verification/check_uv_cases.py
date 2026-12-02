"""Two direct checks for the proposed UV fix; no MD/native evidence is used."""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proposals.quality.uv_boundary_alignment import (
    UVAnchor,
    UVBoundaryError,
    enumerate_boundary_transforms,
    select_boundary_transform,
    transform2,
)

MATRIX = ((80.0, 7.0, -10.0), (-3.0, 70.0, 5.0))


def uv_from_mm(point):
    x, y = point[0] + 10.0, point[1] - 5.0
    determinant = 80.0 * 70.0 - 7.0 * -3.0
    return ((70.0 * x - 7.0 * y) / determinant, (3.0 * x + 80.0 * y) / determinant)


def sampled_boundary(corners, subdivisions):
    original_mm, corner_indices = [], []
    for i, (a, count) in enumerate(zip(corners, subdivisions, strict=True)):
        corner_indices.append(len(original_mm))
        b = corners[(i + 1) % len(corners)]
        original_mm.extend(
            (a[0] + (b[0] - a[0]) * j / count, a[1] + (b[1] - a[1]) * j / count)
            for j in range(count)
        )
    return [uv_from_mm(point) for point in original_mm], original_mm, corner_indices


def check_dense_boundary_and_original_points():
    native = [(0.0, 0.0), (60.0, 0.0), (73.0, 27.0), (40.0, 53.0), (0.0, 37.0)]
    uv, original_mm, _ = sampled_boundary(native, [3, 4, 5, 6, 7])
    candidates = enumerate_boundary_transforms(uv, native, 0.001)
    selected = select_boundary_transform(candidates, tolerance_mm=0.001)
    assert len(uv) == 25 and len(native) == 5
    assert {i for span in selected.uv_spans for i in span} == set(range(len(uv)))
    assert (
        max(
            math.dist(transform2(selected.matrix, p), q)
            for p, q in zip(uv, original_mm, strict=True)
        )
        < 1e-8
    )

    # A coarse simplification proposal must not hide an out-of-tolerance point.
    bent = list(uv)
    bent[1] = (bent[1][0], bent[1][1] + 0.03)
    try:
        enumerate_boundary_transforms(bent, native, 0.001, simplification_tolerance_uv=0.05)
    except UVBoundaryError:
        pass
    else:
        raise AssertionError("Original boundary deviation was accepted")


def check_symmetric_boundary_requires_anchors():
    native = [(0.0, 0.0), (40.0, 0.0), (40.0, 20.0), (0.0, 20.0)]
    uv, original_mm, corner_indices = sampled_boundary(native, [3, 3, 3, 3])
    candidates = enumerate_boundary_transforms(uv, native, 0.001)
    assert len(candidates) > 1
    try:
        select_boundary_transform(candidates, tolerance_mm=0.001)
    except UVBoundaryError as error:
        assert error.reason_code == "UV_NATIVE_TRANSFORM_AMBIGUOUS_OR_UNQUALIFIED"
    else:
        raise AssertionError("Unanchored symmetric panel was accepted")
    anchors = tuple(UVAnchor(corner_indices[i], native[i]) for i in (0, 1, 2))
    selected = select_boundary_transform(
        candidates, texture_coordinates=uv, anchors=anchors, tolerance_mm=0.001
    )
    assert (
        max(
            math.dist(transform2(selected.matrix, p), q)
            for p, q in zip(uv, original_mm, strict=True)
        )
        < 1e-8
    )


if __name__ == "__main__":
    check_dense_boundary_and_original_points()
    check_symmetric_boundary_requires_anchors()
    print("2 direct UV cases passed (pure calculation; no MD execution)")
