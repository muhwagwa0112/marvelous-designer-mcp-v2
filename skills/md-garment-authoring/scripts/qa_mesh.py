"""Compatibility launcher for the fixed packaged Blender program."""
import sys
from pathlib import Path

checkout = Path(__file__).resolve().parents[3] / 'src'
if checkout.is_dir():
    sys.path.insert(0, str(checkout))

from marvd_mcp.blender.qa_mesh import main, render_quality

if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1:])
