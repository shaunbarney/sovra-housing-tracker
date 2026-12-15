"""Durable listing identities, price events and per-watch scan history."""

import sqlite3
from contextlib import closing, contextmanager
from statistics import median
from unicodedata import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY,
    area TEXT NOT NULL,
    area_key TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('buy', 'rent')),
    active INTEGER NOT NULL DEFAULT 1,
    UNIQUE (area_key, purpose)
);
CREATE TABLE IF NOT EXISTS listings (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    title TEXT NOT NULL,
    price INTEGER NOT NULL CHECK (price > 0),
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (source, external_id, purpose)
);
CREATE TABLE IF NOT EXISTS sightings (
    watch_id INTEGER NOT NULL REFERENCES watches(id),
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    last_price INTEGER CHECK (last_price > 0),
    PRIMARY KEY (watch_id, source, external_id, purpose),
    FOREIGN KEY (source, external_id, purpose) REFERENCES listings
);
CREATE TABLE IF NOT EXISTS prices (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    seen TEXT NOT NULL,
    price INTEGER NOT NULL CHECK (price > 0),
    FOREIGN KEY (source, external_id, purpose) REFERENCES listings
);
CREATE TABLE IF NOT EXISTS detail_checks (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (source, external_id, purpose),
    FOREIGN KEY (source, external_id, purpose) REFERENCES listings
);
CREATE INDEX IF NOT EXISTS price_history ON prices (source, external_id, purpose, id);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    watch_id INTEGER NOT NULL REFERENCES watches(id),
    day TEXT NOT NULL,
    seen TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('complete', 'sample', 'failed')),
    total INTEGER,
    observed INTEGER,
    median_price REAL,
    new_count INTEGER,
    change_count INTEGER,
    detail_count INTEGER NOT NULL DEFAULT 0,
    detail_error TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS watch_runs ON runs (watch_id, day, id);
"""


def area_name(area):
    name = " ".join(normalize("NFKC", area).split())
    if not name or len(name) > 120 or not any(char.isalnum() for char in name):
        raise ValueError("Enter an area name of up to 120 characters.")
    if any(not char.isprintable() for char in name):
        raise ValueError("The area name contains an unsupported character.")
    return name


def open_store(path):
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.executescript(SCHEMA)
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if not any(column["name"] == "last_price" for column in connection.execute("PRAGMA table_info(sightings)")):
            connection.execute("ALTER TABLE sightings ADD COLUMN last_price INTEGER CHECK (last_price > 0)")
    return closing(connection)


@contextmanager
def scanner_lock(path):
    """Hold an OS-managed SQLite lock for scans without blocking the data store."""
    with closing(sqlite3.connect(path, timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise ValueError("A housing scanner is already running for this data folder.") from None
            raise
        yield


def track(db, area, purpose):
    name = area_name(area)
    with db:
        return db.execute(
            """INSERT INTO watches (area, area_key, purpose) VALUES (?, ?, ?)
            ON CONFLICT (area_key, purpose) DO UPDATE SET active = 1
            RETURNING *""",
            (name, name.lower(), purpose),
        ).fetchone()


def is_due(db, watch_id, day):
    return db.execute(
        """SELECT 1 FROM watches WHERE id = ? AND active = 1 AND NOT EXISTS (
            SELECT 1 FROM runs WHERE watch_id = ? AND day >= ?
            AND status IN ('complete', 'sample')
        )""",
        (watch_id, watch_id, day),
    ).fetchone() is not None


def due_details(db, watch, scan, day, limit):
    """Rotate earlier listings back into a sampled search without treating misses as removals."""
    observed = {listing.external_id for listing in scan.listings}
    candidates = db.execute(
        """SELECT s.external_id FROM sightings s
        JOIN listings l USING (source, external_id, purpose)
        LEFT JOIN detail_checks d USING (source, external_id, purpose)
        WHERE s.watch_id = ? AND s.source = ? AND (d.day IS NULL OR d.day < ?)
        AND date(l.last_seen, '+4 hours') < ?
        ORDER BY coalesce(d.day, ''), l.last_seen, s.external_id""",
        (watch["id"], scan.source, day, day),
    )
    result = []
    for row in candidates:
        if row["external_id"] not in observed:
            result.append(row["external_id"])
            if len(result) == limit:
                break
    return result


def record(db, watch, day, seen, scan, checked=(), detail_error=None):
    """Commit a scan once, including all observations and its market statistics."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not is_due(db, watch["id"], day):
            return False
        new_count = 0
        change_count = 0
        for external_id, _listing in checked:
            db.execute(
                """INSERT INTO detail_checks VALUES (?, ?, ?, ?)
                ON CONFLICT (source, external_id, purpose) DO UPDATE SET day = excluded.day""",
                (scan.source, external_id, watch["purpose"], day),
            )
        reobserved = [listing for _, listing in checked if listing is not None]
        for listing in (*scan.listings, *reobserved):
            key = (scan.source, listing.external_id, watch["purpose"])
            previous = db.execute(
                "SELECT price, last_seen FROM listings WHERE (source, external_id, purpose) = (?, ?, ?)",
                key,
            ).fetchone()
            if previous is None or seen >= previous["last_seen"]:
                db.execute(
                    """INSERT INTO listings VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (source, external_id, purpose) DO UPDATE SET
                        title = excluded.title, price = excluded.price, last_seen = excluded.last_seen""",
                    (*key, listing.title, listing.price, seen, seen),
                )
                if previous is None or previous["price"] != listing.price:
                    db.execute(
                        """INSERT INTO prices (source, external_id, purpose, seen, price)
                        VALUES (?, ?, ?, ?, ?)""",
                        (*key, seen, listing.price),
                    )
            prior_sighting = db.execute(
                """SELECT last_seen, coalesce(last_price, (
                    SELECT price FROM prices p
                    WHERE p.source = s.source AND p.external_id = s.external_id
                    AND p.purpose = s.purpose AND p.seen <= s.last_seen
                    ORDER BY id DESC LIMIT 1
                )) AS last_price FROM sightings s
                WHERE (watch_id, source, external_id, purpose) = (?, ?, ?, ?)""",
                (watch["id"], *key),
            ).fetchone()
            if prior_sighting is None:
                new_count += 1
            elif seen >= prior_sighting["last_seen"] and prior_sighting["last_price"] is not None:
                change_count += prior_sighting["last_price"] != listing.price
            db.execute(
                """INSERT INTO sightings (watch_id, source, external_id, purpose, first_seen, last_seen, last_price)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (watch_id, source, external_id, purpose) DO UPDATE SET
                    last_seen = excluded.last_seen, last_price = excluded.last_price
                    WHERE excluded.last_seen >= sightings.last_seen""",
                (watch["id"], *key, seen, seen, listing.price),
            )
        prices = [listing.price for listing in scan.listings]
        db.execute(
            """INSERT INTO runs (watch_id, day, seen, status, total, observed,
                                 median_price, new_count, change_count, detail_count, detail_error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (watch["id"], day, seen, "complete" if scan.complete else "sample",
             scan.total, len(prices), median(prices) if prices else None, new_count, change_count,
             len(checked), detail_error),
        )
    return True


def record_failure(db, watch_id, day, seen, error):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if is_due(db, watch_id, day):
            db.execute(
                "INSERT INTO runs (watch_id, day, seen, status, error) VALUES (?, ?, ?, 'failed', ?)",
                (watch_id, day, seen, str(error)),
            )


def snapshot(db):
    """Export chart data and a recent listing view. The database keeps full history."""
    with db:
        db.execute("BEGIN")
        result = {"format": "sovra-housing/v1", "watches": []}
        for row in db.execute("SELECT id, area, purpose, active FROM watches ORDER BY area_key, purpose"):
            watch = dict(row)
            watch_id = watch.pop("id")
            watch["runs"] = [
                dict(run) for run in reversed(db.execute(
                    """SELECT day, seen, status, total, observed, median_price, new_count, change_count, detail_count, detail_error, error
                    FROM runs
                    WHERE id IN (SELECT max(id) FROM runs WHERE watch_id = ? GROUP BY day)
                    ORDER BY day DESC LIMIT 90""",
                    (watch_id,),
                ).fetchall())
            ]
            watch["listing_count"] = db.execute(
                "SELECT count(*) FROM sightings WHERE watch_id = ?", (watch_id,),
            ).fetchone()[0]
            watch["listings"] = []
            rows = db.execute(
                """SELECT source, external_id, purpose, title, price, s.first_seen, s.last_seen
                FROM sightings s JOIN listings l USING (source, external_id, purpose)
                WHERE watch_id = ? ORDER BY s.last_seen DESC, s.first_seen DESC, source, external_id
                LIMIT 100""",
                (watch_id,),
            )
            for listing_row in rows:
                listing = dict(listing_row)
                listing["prices"] = [dict(price) for price in reversed(db.execute(
                    """SELECT seen, price FROM prices
                    WHERE (source, external_id, purpose) = (?, ?, ?) ORDER BY id DESC LIMIT 30""",
                    (listing["source"], listing["external_id"], listing.pop("purpose")),
                ).fetchall())]
                watch["listings"].append(listing)
            result["watches"].append(watch)
    return result
