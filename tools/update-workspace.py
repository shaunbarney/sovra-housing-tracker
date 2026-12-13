#!/usr/bin/env python3
"""Write the workspace file checksums Sovra checks before it opens the page."""

import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "sovra-workspace.json"
WORKSPACE = ROOT / "workspace"


def checksums():
    assets = {}
    for path in sorted(WORKSPACE.iterdir()):
        if path.is_file():
            assets[f"workspace/{path.name}"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return assets


def main():
    manifest = json.loads(MANIFEST.read_text())
    assets = checksums()
    if "--check" in sys.argv:
        if manifest.get("assets") != assets:
            sys.exit("sovra-workspace.json checksums do not match the workspace files")
        return
    manifest["assets"] = assets
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
