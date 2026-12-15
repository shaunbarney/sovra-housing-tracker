"""Track an area, scan due watches and write a read-only dashboard snapshot."""

import argparse
import json
import os
import sqlite3
import sys
import subprocess
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .companion import PLUGIN_ID, app_data, compact, paths, plugin_enabled, sync_watches
from .provider import Bayut, FeedError, ListingUnavailable
from .service import install, key
from .store import area_name, due_details, is_due, open_store, record, record_failure, scanner_lock, snapshot, track

UAE_TIME = timezone(timedelta(hours=4), "GST")
DEFAULT_DATA = Path.home() / ".sovra-housing"


def stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec="microseconds")


def refresh(db, feed, now, report=print, detail_limit=0):
    day = now.astimezone(UAE_TIME).date().isoformat()
    failed = False
    watches = db.execute("SELECT * FROM watches WHERE active = 1 ORDER BY id").fetchall()
    for watch in watches:
        if not is_due(db, watch["id"], day):
            continue
        label = f'{watch["area"]} ({watch["purpose"]})'
        try:
            if isinstance(feed, FeedError):
                raise feed
            scan = feed.scan(watch["area"], watch["purpose"])
        except FeedError as error:
            record_failure(db, watch["id"], day, stamp(now), error)
            report(f"{label}: {error}")
            failed = True
        else:
            checked = []
            detail_error = None
            if not scan.complete and detail_limit:
                for external_id in due_details(db, watch, scan, day, detail_limit):
                    try:
                        listing = feed.details(external_id, watch["purpose"])
                    except ListingUnavailable:
                        listing = None
                    except FeedError as error:
                        detail_error = str(error)
                        report(f"{label}: Earlier listing checks stopped. {detail_error}")
                        break
                    checked.append((external_id, listing))
            if record(db, watch, day, stamp(now), scan, checked, detail_error):
                coverage = "complete" if scan.complete else "sample"
                report(f"{label}: {len(scan.listings)} unique listings ({coverage}).")
    return not failed


def write_snapshot(db, destination, companion=None):
    data = snapshot(db)
    data["updated_at"] = stamp(datetime.now(timezone.utc))
    atomic_write(destination, json.dumps(data, ensure_ascii=False).encode())
    if companion is not None:
        atomic_write(companion, compact(data))


def atomic_write(destination, payload):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def page_limit(value):
    number = int(value)
    if not 1 <= number <= 50:
        raise argparse.ArgumentTypeError("Choose between 1 and 50 pages per watch.")
    return number


def detail_budget(value):
    number = int(value)
    if not 0 <= number <= 50:
        raise argparse.ArgumentTypeError("Choose between 0 and 50 earlier listing checks per watch.")
    return number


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
        scan.add_argument("--max-pages", type=page_limit, default=10)
        scan.add_argument("--recheck-limit", type=detail_budget, default=6)
    service.add_argument("--replace-key", action="store_true", help="Replace the encrypted provider key and restart the scanner.")
    commands.add_parser("export")
    return parser.parse_args()


def main():
    opts = arguments()
    os.umask(0o077)
    folder = opts.data.expanduser().resolve()
    if opts.command == "install-service":
        sovra_data = (opts.sovra_data or app_data()).expanduser().resolve()
        paths(sovra_data, opts.plugin_id)
        install(folder, sovra_data, opts.plugin_id, opts.max_pages, opts.recheck_limit, opts.replace_key)
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / "housing-snapshot.json"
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
            try:
                feed = Bayut(key(), opts.max_pages)
            except FeedError as error:
                feed = error
            disabled_reported = False
            while True:
                if companion is not None:
                    try:
                        enabled = plugin_enabled(companion.parent, opts.plugin_id)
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
                success = refresh(
                    db, feed, datetime.now(timezone.utc), lambda line: print(line, flush=True),
                    detail_limit=opts.recheck_limit,
                )
                write_snapshot(db, destination, companion)
                if opts.command == "scan":
                    return 0 if success else 1
                if isinstance(feed, FeedError):
                    return 1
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
