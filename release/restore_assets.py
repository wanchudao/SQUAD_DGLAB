"""Restore corresponding release resources into a fresh checkout."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()

def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python release/restore_assets.py <release.zip>")
    folder = Path(__file__).resolve().parent
    root = folder.parent
    manifest = json.loads((folder / "runtime-assets.json").read_bytes())
    with Path(sys.argv[1]).open("rb") as source:
        if digest(source) != manifest["sha256"]:
            raise SystemExit("Wrong archive SHA-256")
        with zipfile.ZipFile(source) as archive:
            for name, entry in manifest["files"].items():
                target = (root / name).resolve()
                if not target.is_relative_to(root):
                    raise SystemExit("Invalid resource path")
                if target.exists():
                    with target.open("rb") as current:
                        if digest(current) != entry["sha256"]:
                            raise SystemExit(f"Existing resource differs: {name}")
                    continue
                data = archive.read(entry["entry"])
                if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                    raise SystemExit(f"Resource checksum failed: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as output:
                    output.write(data)
    print(f"Verified {len(manifest['files'])} release resources.")

if __name__ == "__main__":
    main()
