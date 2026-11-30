"""Unpack the data pack zip into data/pack, stripping its top folder.

Runs on the host with the standard library only, before the containers exist.
Usage: python3 -I scripts/unpack_pack.py <zip> <target>
Files are only read and written; nothing in the pack is executed.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path, PurePosixPath


def unpack(zip_path: Path, target: Path) -> int:
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            parts = PurePosixPath(member.filename).parts
            if len(parts) < 2 or member.is_dir() or "__MACOSX" in parts:
                continue
            relative = Path(*parts[1:])
            destination = (target / relative).resolve()
            if not destination.is_relative_to(target):
                raise ValueError(f"Refusing a path outside the target: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(archive.read(member))
            count += 1
    return count


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python3 -I scripts/unpack_pack.py <zip> <target>")
        return 2
    zip_path, target = Path(sys.argv[1]), Path(sys.argv[2])
    if not zip_path.is_file():
        print(f"Data pack zip not found at {zip_path}. Set DATA_PACK_ZIP in .env.")
        return 1
    count = unpack(zip_path, target)
    if not (target / "kb" / "runbooks" / "printer-offline.md").exists():
        print("The zip did not contain the expected kb/runbooks folder.")
        return 1
    print(f"Unpacked {count} files into {target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
