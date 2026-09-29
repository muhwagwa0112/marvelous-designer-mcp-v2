"""Install an extracted F09 wheel without registering or launching MD."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    identity = json.loads((root / "INSTALL_IDENTITY.json").read_text(encoding="utf-8"))
    refs = [*identity["files"], {**identity["wheel"], "path": Path(identity["wheel"]["path"]).name}]
    for ref in refs:
        path = root / ref["path"]
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("INSTALL_INPUT_ESCAPE")
        raw = path.read_bytes()
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("INSTALL_INPUT_CHANGED:" + ref["path"])
    dest = args.destination.resolve()
    dest.mkdir(parents=True, exist_ok=False)
    commands = [["uv", "venv", "--python", "3.12", str(dest / "venv")]]
    python = dest / "venv/Scripts/python.exe"
    wheel = root / Path(identity["wheel"]["path"]).name
    commands.append(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(python),
            "--constraint",
            str(root / "constraints.txt"),
            "marvd-mcp[usd] @ " + wheel.as_uri(),
        ]
    )
    code = (
        """import json,sys
from pathlib import Path
from marvd_mcp.install_v3 import shadow_install
from marvd_mcp.qualification.fixture_layout import artifact_only_install_layout, """
        """provision_fixture_authority
root,dest=map(Path,sys.argv[1:])
read=lambda name:json.loads((root/name).read_text(encoding='utf-8'))
layout=artifact_only_install_layout(dest)
provision_fixture_authority(layout)
result=shadow_install(destination=dest/'candidate',artifact_root=Path(layout['artifact_root']),
 authority_root=Path(layout['authority_root']),native_bindings=read('bindings.json'),
 domain_profiles=read('domain-profiles.json'),profile_id='final-candidate',
 profile_version=4,register=False)
result['installation_layout']=layout
(dest/'local-install.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({'deployment':result['deployment_path'],'registration_performed':False,'native_verified':False,
 'native_job_compatible':False,'native_job_reason':layout['native_job_reason']}))
"""
    )
    commands.append([str(python), "-I", "-c", code, str(root), str(dest)])
    for i, command in enumerate(commands):
        with (dest / f"install-{i}.log").open("wb") as log:
            result = subprocess.run(command, cwd=dest, stdout=log, stderr=subprocess.STDOUT)
        (dest / f"install-{i}.command.json").write_text(
            json.dumps(dict(argv=command, returncode=result.returncode)), encoding="utf-8"
        )
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
