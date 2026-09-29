"""Throwaway: create a minimal cube FBX for inspector bring-up (Blender child)."""

import sys
from pathlib import Path

import bpy


def main():
    arguments = sys.argv[sys.argv.index('--') + 1 :]
    output = Path(arguments[0])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    bpy.ops.export_scene.fbx(filepath=str(output), use_selection=False, add_leaf_bones=False)
    print('WROTE', output)


main()
