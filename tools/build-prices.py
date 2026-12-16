#!/usr/bin/env python3
"""Build the sandboxed price checker into plugin.wasm (needs Rust and its wasm target)."""

import os
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
CRATE = ROOT / "prices"
TARGET = "wasm32-unknown-unknown"


def main():
    home = pathlib.Path(os.environ.get("CARGO_HOME") or pathlib.Path.home() / ".cargo")
    sysroot = subprocess.run(
        ["rustc", "--print", "sysroot"], check=True, text=True, capture_output=True, cwd=CRATE,
    ).stdout.strip()
    # Keep this computer's folder names out of the published file.
    flags = "\x1f".join(
        f"--remap-path-prefix={path}={name}"
        for path, name in ((sysroot, "/rust"), (home, "/cargo"), (CRATE, "/plugin"))
    )
    subprocess.run(
        ["cargo", "build", "--release", "--locked", "--target", TARGET],
        check=True, cwd=CRATE, env={**os.environ, "CARGO_ENCODED_RUSTFLAGS": flags},
    )
    target = pathlib.Path(os.environ.get("CARGO_TARGET_DIR") or CRATE / "target")
    shutil.copyfile(target / TARGET / "release/sovra_home_prices.wasm", ROOT / "plugin.wasm")


if __name__ == "__main__":
    main()
