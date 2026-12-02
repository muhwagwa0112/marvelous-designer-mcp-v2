"""Run the approved-batch CLI using this checkout's package."""

import sys
from pathlib import Path


def main():
    repository = Path(__file__).resolve().parents[1]
    source = repository / "src"
    sys.path[:0] = [str(source), str(repository)]
    from marvd_mcp import completion_batch

    if not Path(completion_batch.__file__).resolve().is_relative_to(source):
        raise RuntimeError("COMPLETION_SERVER_SOURCE_MISMATCH")
    completion_batch.main()


if __name__ == "__main__":
    main()
