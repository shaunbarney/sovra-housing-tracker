"""Exchange scoped JSON with the installed Sovra workspace."""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

from .store import area_name

PLUGIN_ID = "io.github.shaunbarney.sovra-housing-tracker"
MAX_BYTES = 64 * 1024
MAX_WATCHES = 12


def app_data():
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/com.Sovra.SovraHarness"
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "Sovra/SovraHarness/data"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "sovraharness"


def paths(data, plugin_id):
    if not re.fullmatch(r"io\.github\.(?:shaunbarney\.sovra-housing-tracker|local\.[a-z0-9-]{1,110})", plugin_id):
        raise ValueError("Choose the housing plugin ID shown by Sovra.")
    digest = hashlib.sha256(plugin_id.encode()).hexdigest()
    directory = data / "plugins"
    return (
        directory / f"workspace-{digest}-1.json",
        directory / f"workspace-{digest}-1.snapshot.json",
    )


def plugin_enabled(directory, plugin_id):
    """Honor the switch in Sovra's local plugin library before scanning."""
    path = directory / "plugins.json"
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError
        installed = json.loads(raw)["installed"]
        if not isinstance(installed, list):
            raise ValueError
        return any(entry["entry"]["id"] == plugin_id and entry.get("enabled") is True for entry in installed)
    except FileNotFoundError:
        return False
    except (KeyError, TypeError, ValueError):
        raise ValueError("Sovra's installed plugins could not be checked. The scanner is waiting.") from None


def sync_watches(db, path):
    """Read only watch settings. The saved-homes book belongs to the workspace."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("The housing workspace save must be a regular file.")
    except FileNotFoundError:
        return
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 257)
        if len(raw) > MAX_BYTES + 256:
            raise ValueError
        watches = json.loads(raw)["value"].get("daily_watches", [])
        if not isinstance(watches, list) or len(watches) > MAX_WATCHES:
            raise ValueError
        clean = []
        identities = set()
        for watch in watches:
            name = area_name(watch["area"])
            purpose = watch["purpose"]
            active = watch["active"]
            key = (name.lower(), purpose)
            if purpose not in ("buy", "rent") or type(active) is not bool or key in identities:
                raise ValueError
            identities.add(key)
            clean.append((name, name.lower(), purpose, int(active)))
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ValueError("The housing workspace watch settings could not be read.") from None
    with db:
        db.executemany(
            """INSERT INTO watches (area, area_key, purpose, active) VALUES (?, ?, ?, ?)
            ON CONFLICT (area_key, purpose) DO UPDATE SET active = excluded.active""", clean,
        )


def compact(snapshot):
    """Allocate display space fairly across watches; leave history in SQLite."""
    def encode():
        return json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()

    watches = snapshot["watches"]
    payload = encode()
    if len(payload) <= MAX_BYTES:
        return payload
    snapshot["preview_limited"] = True
    for per_watch in (20, 10, 5, 2, 0):
        for watch in watches:
            del watch["listings"][per_watch:]
            for listing in watch["listings"]:
                del listing["prices"][:-8]
        payload = encode()
        if len(payload) <= MAX_BYTES:
            return payload
    for per_watch in (45, 22, 10, 5, 1, 0):
        for watch in watches:
            if per_watch:
                del watch["runs"][:-per_watch]
            else:
                watch["runs"].clear()
        payload = encode()
        if len(payload) <= MAX_BYTES:
            return payload
    raise ValueError("There are too many watches for the Sovra snapshot.")
