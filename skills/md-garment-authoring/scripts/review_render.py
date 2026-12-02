"""Compatibility launcher for the fixed packaged Blender program."""

import runpy
import sys
from pathlib import Path

checkout = Path(__file__).resolve().parents[3] / 'src'
if checkout.is_dir():
    sys.path.insert(0, str(checkout))

if __name__ == '__main__':
    runpy.run_module('marvd_mcp.blender.review_render', run_name='__main__')
