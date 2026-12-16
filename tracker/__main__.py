"""Track an area, scan due watches and write a read-only dashboard snapshot."""

import argparse
import json
import os
import sqlite3
import sys
import subprocess
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

from .companion import PLUGIN_ID, app_data, atomic_write, compact, paths, plugin_enabled, sync_watches
from .dashboard import open_dashboard
from .provider import FeedError, ListingFeed, UAE_TIME, feed_location
from .service import install
from .store import area_name, is_due, open_store, record, record_failure, scanner_lock, snapshot, track

DEFAULT_DATA = Path.home() / ".sovra-housing"


def stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec="microseconds")


def refresh(db, feed, now, report=print):
    day = now.astimezone(UAE_TIME).date().isoformat()
    failed = False
    watches = db.execute("SELECT * FROM watches WHERE active = 1 ORDER BY id").fetchall()
    for watch in watches:
        if not is_due(db, watch["id"], day):
            continue
        label = f'{watch["area"]} ({watch["purpose"]})'
        try:
            scan = feed.scan(watch["area"], watch["purpose"])
        except FeedError as error:
            record_failure(db, watch["id"], day, stamp(now), error)
            report(f"{label}: {error}")
            failed = True
        else:
            if record(db, watch, day, stamp(scan.observed_at or now), scan):
                coverage = "complete" if scan.complete else "sample"
                report(f"{label}: {len(scan.listings)} unique listings ({coverage}).")
    return not failed


def write_snapshot(db, destination, companion=None):
    data = snapshot(db)
    data["updated_at"] = stamp(datetime.now(timezone.utc))
    atomic_write(destination, json.dumps(data, ensure_ascii=False).encode())
    if companion is not None:
        atomic_write(companion, compact(data))


def arguments():
    parser = argparse.ArgumentParser(prog="python3 -m tracker", description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--with-sovra", action="store_true", help="Update the installed Sovra housing workspace.")
    parser.add_argument("--sovra-data", type=Path, help="Override the Sovra app-data root.")
    parser.add_argument("--plugin-id", default=PLUGIN_ID, help="Use the ID of a locally installed test copy.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("track", "pause"):
        watch = commands.add_parser(name)
        watch.add_argument("area", nargs="+")
        watch.add_argument("--purpose", choices=("buy", "rent"), default="buy")
    scan_once = commands.add_parser("scan")
    scan_loop = commands.add_parser("run")
    service = commands.add_parser("install-service", help="Set up the Linux background scanner.")
    for scan in (scan_once, scan_loop, service):
        scan.add_argument("--feed", required=True, help="Local file or public HTTPS listing feed.")
        scan.add_argument("--xml-source", help="Stable source ID for a UAE agency XML feed.")
    dashboard = commands.add_parser("serve", help="Open the local browser dashboard.")
    dashboard.add_argument("--port", type=int, default=8765)
    commands.add_parser("export")
    return parser.parse_args()


def main():
    opts = arguments()
    os.umask(0o077)
    folder = opts.data.expanduser().resolve()
    if opts.command == "install-service":
        sovra_data = (opts.sovra_data or app_data()).expanduser().resolve() if opts.with_sovra else None
        if sovra_data is not None:
            paths(sovra_data, opts.plugin_id)
        install(folder, sovra_data, opts.plugin_id, feed_location(opts.feed), opts.xml_source)
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / "housing-snapshot.json"
    state_path = folder / "dashboard-state.json"
    if opts.command == "serve":
        with open_dashboard(opts.port, state_path, destination) as server:
            print(f"Housing dashboard at http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
        return 0
    companion = None
    if opts.with_sovra:
        state_path, companion = paths((opts.sovra_data or app_data()).expanduser().resolve(), opts.plugin_id)
        if not companion.parent.is_dir() or companion.parent.is_symlink():
            raise ValueError("Open the Homes plugin in Sovra first, or pass its app-data folder.")
    lock = scanner_lock(folder / "scanner.sqlite3") if opts.command in ("scan", "run") else nullcontext()
    with lock, open_store(folder / "housing.sqlite3") as db:
        if opts.command in ("track", "pause"):
            area = " ".join(opts.area)
            if opts.command == "track":
                row = track(db, area, opts.purpose)
                print(f'Tracking {row["area"]} ({row["purpose"]}) once per Abu Dhabi calendar day.')
            else:
                with db:
                    result = db.execute("UPDATE watches SET active = 0 WHERE area_key = ? AND purpose = ?",
                                        (area_name(area).lower(), opts.purpose))
                if not result.rowcount:
                    raise ValueError("That area and listing type are not being tracked.")
                print(f"Paused {area} ({opts.purpose}).")
        if opts.command in ("scan", "run"):
            location = feed_location(opts.feed)
            disabled_reported = False
            while True:
                try:
                    enabled = companion is None or plugin_enabled(companion.parent, opts.plugin_id)
                    if enabled:
                        sync_watches(db, state_path)
                except ValueError as error:
                    print(error, file=sys.stderr, flush=True)
                    if opts.command == "scan":
                        return 1
                    time.sleep(60)
                    continue
                if not enabled:
                    if not disabled_reported:
                        print("Turn on the housing tracker in Sovra to start scanning.", flush=True)
                        disabled_reported = True
                    if opts.command == "scan":
                        return 1
                    time.sleep(60)
                    continue
                disabled_reported = False
                now = datetime.now(timezone.utc)
                success = refresh(db, ListingFeed(location, now, opts.xml_source), now, lambda line: print(line, flush=True))
                write_snapshot(db, destination, companion)
                if opts.command == "scan":
                    return 0 if success else 1
                time.sleep(60 if success else 900)
        write_snapshot(db, destination, companion)
        print(destination)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, FeedError, sqlite3.Error, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
