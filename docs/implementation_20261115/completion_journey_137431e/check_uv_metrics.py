"""Narrow pure regression check for output_quality_uv_index.patch.

Usage: python check_uv_metrics.py ORIGINAL_OUTPUT_QUALITY APPLIED_OUTPUT_QUALITY
                                GARMENT_UV_REST GARMENT_REST
Loads the unchanged AST bodies of the real numeric functions/index/exception.
No native session, fixture authority, consumer or observed quality is simulated.
"""

import ast
import collections
import math
import sys
import types
from pathlib import Path


def selected(path, predicate):
    tree = ast.parse(Path(path).read_text())
    return [node for node in tree.body if predicate(node)]


def evaluate(nodes, module):
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    body = ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[]))
    exec(compile(body, "<unaltered-numeric-source-ast>", "exec"), module.__dict__)


def main(paths):
    original, applied, uv_source, rest_source = paths
    package = types.ModuleType("_uv_direct_check")
    package.__path__ = []
    sys.modules[package.__name__] = package
    spatial = types.ModuleType(package.__name__ + ".garment_uv_rest")
    evaluate(
        selected(
            rest_source,
            lambda node: isinstance(node, ast.ClassDef) and node.name == "RestCaptureUnavailable",
        ),
        spatial,
    )
    evaluate(
        selected(
            uv_source,
            lambda node: (
                isinstance(node, (ast.ClassDef, ast.FunctionDef))
                and node.name in {"_TriangleIndex", "_require"}
                or isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "MAX_COMPARISONS" for t in node.targets)
            ),
        ),
        spatial,
    )
    sys.modules[spatial.__name__] = spatial
    functions = []
    for name, path in (("old", original), ("new", applied)):
        module = types.ModuleType(package.__name__ + "." + name)
        module.__package__ = package.__name__
        module.math, module.defaultdict = math, collections.defaultdict
        evaluate(selected(path, lambda node: isinstance(node, ast.FunctionDef)), module)
        functions.append(module.mesh_metrics)
    profile = types.SimpleNamespace(uv_domain=(-0.25, -0.25, 1.25, 1.25), intentional_uv_stacks=())

    def mesh(points, faces, uv=None):
        return {
            "vertices": [[float(x), float(y), 0.0] for x, y in points],
            "faces": faces,
            "texture_coordinates": uv or points,
            "face_corners": [[[index, index, 0] for index in face] for face in faces],
            "normals": [[0.0, 0.0, 1.0]],
            "face_scopes": [{"object": "panel", "groups": []} for face in faces],
        }

    small = mesh(
        [
            [0, 0],
            [0.5, 0],
            [0.5, 0.5],
            [0, 0.5],
            [0.75, 0],
            [1, 0],
            [1, 0.5],
            [0.75, 0.5],
            [0.125, 0.125],
            [0.375, 0.125],
            [0.125, 0.375],
        ],
        [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7], [8, 9, 10]],
    )
    metrics = ("uv_density_min", "uv_density_max", "uv_padding_min", "uv_overlap_pairs")
    previous, current = [function(small, profile) for function in functions]
    assert all(previous[key] == current[key] for key in metrics), (previous, current)
    n = 32
    points = [[i / n, j / n] for j in range(n + 1) for i in range(n + 1)]
    faces = []
    for j in range(n):
        for i in range(n):
            a = j * (n + 1) + i
            faces.extend([[a, a + 1, a + n + 2], [a, a + n + 2, a + n + 1]])
    grid = mesh(points, faces)
    before = functions[0](grid, profile)
    after = functions[1](grid, profile)
    assert before["_unavailable_reasons"]["uv_overlap_pairs"] == "OUTPUT_UV_WORK_LIMIT", before
    assert "_unavailable_reasons" not in after, after
    assert [after[key] for key in metrics] == [1.0, 1.0, 0.25, 0], after
    print(
        {
            "small_metric_equivalence": "PASS",
            "grid_triangles": len(faces),
            "original_grid": "OUTPUT_UV_WORK_LIMIT",
            "applied_grid": "PASS",
            "grid_uv_metrics": {key: after[key] for key in metrics},
        }
    )


if __name__ == "__main__":
    main(sys.argv[1:])
