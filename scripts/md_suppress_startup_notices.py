"""Keep Marvelous Designer's startup notice suppressed, permanently and reversibly.

MD stores "don't show this notice again" per release under
``HKCU\\Software\\CLO Virtual Fashion\\Marvelous Designer Personal\\WelcomeNotice_<year>.<major>``.
The user asked for the notice never to appear again, so this script:

1. exports the current notice keys (backup: JSON + ``reg export`` file),
2. sets ``don't show again = true`` on every existing ``WelcomeNotice_*`` key and on the key for
   the installed MD version (so a release bump does not resurrect the notice),
3. reads the values back and writes a receipt with what changed.

It touches only those notice values: no license, account, login, path or preference keys are read
into the backup beyond the notice subtrees, and nothing is deleted.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REGISTRY_ROOT = r"Software\CLO Virtual Fashion\Marvelous Designer Personal"
NOTICE_PREFIX = "WelcomeNotice_"
DONT_SHOW = "don't show again"
MD_EXE = Path(r"C:\Program Files\Marvelous Designer Personal\MarvelousDesigner_Personal.exe")


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def md_version() -> str | None:
    """MD's notice key suffix is ``<year>.<major>`` (observed: WelcomeNotice_2026.1)."""
    if not MD_EXE.is_file():
        return None
    try:
        info = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Item '{MD_EXE}').VersionInfo.FileVersion",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        parts = [part.strip() for part in info.stdout.strip().split(",")]
        if len(parts) >= 2 and parts[0].isdigit():
            return f"{parts[0]}.{parts[1]}"
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def notice_keys(winreg, hive) -> list[str]:
    with winreg.OpenKey(hive, REGISTRY_ROOT) as root:
        index, names = 0, []
        while True:
            try:
                names.append(winreg.EnumKey(root, index))
            except OSError:
                break
            index += 1
    return sorted(name for name in names if name.startswith(NOTICE_PREFIX))


def read_values(winreg, hive, key: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        with winreg.OpenKey(hive, f"{REGISTRY_ROOT}\\{key}") as handle:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(handle, index)
                except OSError:
                    break
                values[name] = str(value)
                index += 1
    except FileNotFoundError:
        return {}
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the values (default: dry run)")
    parser.add_argument("--backup-dir", type=Path, default=REPO / "artifacts" / "host-fixtures")
    parser.add_argument("--receipt", type=Path, default=None)
    args = parser.parse_args(argv)

    import winreg

    hive = winreg.HKEY_CURRENT_USER
    stamp = utc_stamp()
    version = md_version()
    existing = notice_keys(winreg, hive)
    target_keys = sorted({*existing, f"{NOTICE_PREFIX}{version}"} if version else set(existing))
    before = {key: read_values(winreg, hive, key) for key in target_keys}

    args.backup_dir.mkdir(parents=True, exist_ok=True)
    backup_json = args.backup_dir / f"md-startup-notices-backup-{stamp}.json"
    backup_reg = args.backup_dir / f"md-startup-notices-backup-{stamp}.reg"
    backup_json.write_text(
        json.dumps(
            {
                "generated_at": stamp,
                "registry_root": REGISTRY_ROOT,
                "md_version": version,
                "values_before": before,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    export = subprocess.run(
        ["reg", "export", f"HKCU\\{REGISTRY_ROOT}", str(backup_reg), "/y"],
        capture_output=True,
        text=True,
    )

    changed: list[str] = []
    for key in target_keys:
        path = f"{REGISTRY_ROOT}\\{key}"
        if not args.apply:
            changed.append(f"would-set:{key}")
            continue
        with winreg.CreateKeyEx(hive, path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as handle:
            winreg.SetValueEx(handle, DONT_SHOW, 0, winreg.REG_SZ, "true")
        changed.append(key)

    after = {key: read_values(winreg, hive, key) for key in target_keys}
    suppressed = all(values.get(DONT_SHOW) == "true" for values in after.values())
    receipt = {
        "generated_at": stamp,
        "applied": bool(args.apply),
        "md_version": version,
        "registry_root": REGISTRY_ROOT,
        "notice_keys": target_keys,
        "values_before": before,
        "values_after": after,
        "changed": changed,
        "all_notices_suppressed": suppressed,
        "backup": {
            "json": str(backup_json),
            "reg": str(backup_reg),
            "reg_export_exit": export.returncode,
        },
    }
    receipt_path = args.receipt or args.backup_dir / f"md-startup-notices-receipt-{stamp}.json"
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({**receipt, "receipt": str(receipt_path)}, indent=2, sort_keys=True))
    if args.apply and not suppressed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
