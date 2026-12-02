"""Compatibility launcher for the fixed packaged Blender program."""

import sys
from importlib import import_module
from pathlib import Path

checkout = Path(__file__).resolve().parents[3] / 'src'
if checkout.is_dir():
    sys.path.insert(0, str(checkout))


program = import_module("marvd_mcp.blender.qa_mesh")
main = program.main
render_quality = program.render_quality


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1 :])
