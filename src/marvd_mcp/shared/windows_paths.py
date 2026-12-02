"""Filesystem access to installation-owned files inside legacy Windows host processes."""

import os
from pathlib import Path


def local_io_root(root: Path) -> Path:
    # MD has no longPathAware manifest. Prefix only a canonical local drive root
    # for internal reads, retaining normal paths for identities and receipts.
    root = root.resolve()
    if os.name == "nt" and len(root.drive) == 2 and root.drive[1] == ":":
        return Path("\\\\?\\" + str(root))
    return root
