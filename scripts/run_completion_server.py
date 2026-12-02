"""Run the completion server from this source checkout.

Select this assembled checkout's server code explicitly. Arguments are the
existing server.main CLI, including --deployment and --runtime qualified.
This does not modify the Python environment or the MCP client's configuration.
"""

import sys
from pathlib import Path


def main():
    repository = Path(__file__).resolve().parents[1]
    source = repository / "src"
    if not (source / "marvd_mcp" / "generated_installation_inputs.py").is_file():
        raise RuntimeError("ASSEMBLED_COMPLETION_SOURCE_REQUIRED")
    sys.path[:0] = [str(source), str(repository)]
    from marvd_mcp import server

    if not Path(server.__file__).resolve().is_relative_to(source):
        raise RuntimeError("COMPLETION_SERVER_SOURCE_MISMATCH")
    server.main()


if __name__ == "__main__":
    main()
