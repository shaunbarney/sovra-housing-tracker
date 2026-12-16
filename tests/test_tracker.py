from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tracker.__main__ import refresh
from tracker.companion import PLUGIN_ID, compact, plugin_enabled, sync_watches
from tracker.provider import FeedError, Listing, ListingFeed, Scan, feed_location, parse_agency_xml, parse_feed
from tracker.service import SERVICE, install
from tracker.store import open_store, scanner_lock, snapshot, track


class FixtureFeed:
    def __init__(self):
        self.calls = []
        self.result = Scan("bayut", (Listing("123", "Marina apartment", 900_000),), 1, True)

    def scan(self, area, purpose):
        self.calls.append((area, purpose))
        if isinstance(self.result, FeedError):
            raise self.result
        return self.result


def at(day, hour=4):
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


class TrackingTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(folder)
        self.db = self.enterContext(open_store(self.folder / "housing.sqlite3"))
        self.feed = FixtureFeed()

    def refresh(self, now):
        return refresh(self.db, self.feed, now, lambda _: None)

    def test_one_observation_per_gulf_day_and_price_events_only_on_changes(self):
        first = track(self.db, "Abu Dhabi", "buy")
        self.assertEqual(first["id"], track(self.db, " abu  DHABI ", "buy")["id"])
        self.assertTrue(self.refresh(at(12, 19)))
        self.assertTrue(self.refresh(at(12, 19)))
        self.assertTrue(self.refresh(at(12, 20)))
        self.feed.result = Scan("bayut", (Listing("123", "Updated title", 850_000),), 1, True)
        self.assertTrue(self.refresh(at(14)))
        watch = snapshot(self.db)["watches"][0]
        self.assertEqual(len(self.feed.calls), 3)
        self.assertEqual(watch["listing_count"], 1)
        self.assertEqual([x["price"] for x in watch["listings"][0]["prices"]], [900_000, 850_000])
        self.assertEqual([x["change_count"] for x in watch["runs"]], [0, 0, 1])
        self.assertEqual([x["median_price"] for x in watch["runs"]], [900_000, 900_000, 850_000])

    def test_overlapping_areas_share_one_listing_and_one_initial_price(self):
        track(self.db, "Abu Dhabi", "buy")
        track(self.db, "Al Reem Island", "buy")
        self.refresh(at(12))
        self.assertEqual(self.db.execute("SELECT count(*) FROM listings").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM prices").fetchone()[0], 1)
        self.assertEqual([x["listing_count"] for x in snapshot(self.db)["watches"]], [1, 1])
        self.feed.result = Scan("bayut", (Listing("123", "Marina apartment", 850_000),), 1, True)
        self.refresh(at(13))
        self.assertEqual(self.db.execute("SELECT count(*) FROM prices").fetchone()[0], 2)
        self.assertEqual([x["runs"][-1]["change_count"] for x in snapshot(self.db)["watches"]], [1, 1])
        self.refresh(at(14))
        self.assertEqual([x["runs"][-1]["change_count"] for x in snapshot(self.db)["watches"]], [0, 0])

    def test_legacy_sighting_retains_its_price_baseline(self):
        track(self.db, "Abu Dhabi", "buy")
        self.refresh(at(12))
        with self.db:
            self.db.execute("ALTER TABLE sightings DROP COLUMN last_price")
        self.feed.result = Scan("bayut", (Listing("123", "Marina apartment", 850_000),), 1, True)
        with open_store(self.folder / "housing.sqlite3") as upgraded:
            self.assertTrue(refresh(upgraded, self.feed, at(13), lambda _: None))
            watch = snapshot(upgraded)["watches"][0]
            self.assertEqual(watch["runs"][-1]["change_count"], 1)
            self.assertEqual([event["price"] for event in watch["listings"][0]["prices"]], [900_000, 850_000])

    def test_sample_and_failure_preserve_previously_observed_listings_and_recover(self):
        track(self.db, "Abu Dhabi", "buy")
        self.refresh(at(12))
        self.feed.result = FeedError("Feed unavailable.")
        self.assertFalse(self.refresh(at(13)))
        self.assertEqual(snapshot(self.db)["watches"][0]["runs"][-1]["status"], "failed")
        self.feed.result = Scan("bayut", (Listing("456", "Island villa", 2_000_000),), 800, False)
        self.assertTrue(self.refresh(at(13, 5)))
        watch = snapshot(self.db)["watches"][0]
        self.assertEqual(watch["listing_count"], 2)
        self.assertEqual([x["status"] for x in watch["runs"]], ["complete", "sample"])
        self.assertEqual(watch["runs"][-1]["median_price"], 2_000_000)

    def test_companion_runs_only_for_the_enabled_package(self):
        from json import dumps
        library = self.folder / "plugins.json"
        entries = [{"entry": {"id": "io.github.example.other"}, "enabled": True}]
        self.assertFalse(plugin_enabled(self.folder, PLUGIN_ID))
        housing = {"entry": {"id": PLUGIN_ID}, "enabled": False}
        library.write_text(dumps({"installed": [*entries, housing]}))
        self.assertFalse(plugin_enabled(self.folder, PLUGIN_ID))
        housing["enabled"] = True
        library.write_text(dumps({"installed": [*entries, housing]}))
        self.assertTrue(plugin_enabled(self.folder, PLUGIN_ID))
        library.write_text('{"installed":')
        with self.assertRaisesRegex(ValueError, "could not be checked"):
            plugin_enabled(self.folder, PLUGIN_ID)

    def test_workspace_pause_is_persisted_and_is_scoped_by_purpose(self):
        from json import dumps
        state = self.folder / "state.json"
        watch = {"area": "Abu Dhabi", "purpose": "rent", "active": True}
        state.write_text(dumps({"revision": 1, "value": {"daily_watches": [watch]}}))
        sync_watches(self.db, state)
        self.refresh(at(12))
        watch["active"] = False
        state.write_text(dumps({"revision": 2, "value": {"daily_watches": [watch]}}))
        sync_watches(self.db, state)
        self.refresh(at(13))
        self.assertEqual(self.feed.calls, [("Abu Dhabi", "rent")])
        self.assertEqual(snapshot(self.db)["watches"][0]["active"], 0)

    def test_parallel_collector_is_rejected_and_lock_is_reusable(self):
        path = self.folder / "scanner.sqlite3"
        with scanner_lock(path):
            with self.assertRaisesRegex(ValueError, "already running"):
                with scanner_lock(path):
                    self.fail("the lock must be exclusive")
        with scanner_lock(path):
            pass

    def test_compact_preview_preserves_every_watch_and_its_summary(self):
        import json
        view = {"format": "sovra-housing/v1", "watches": [
            {"area": name, "runs": [{"status": "sample"}],
             "listings": [{"title": "漢" * 200, "prices": []} for _ in range(100)]}
            for name in ("Abu Dhabi", "Dubai")
        ]}
        payload = compact(view)
        self.assertLessEqual(len(payload), 65536)
        preview = json.loads(payload)
        self.assertTrue(preview["preview_limited"])
        self.assertEqual([watch["area"] for watch in preview["watches"]], ["Abu Dhabi", "Dubai"])
        self.assertEqual([watch["runs"][0]["status"] for watch in preview["watches"]], ["sample", "sample"])

    def test_full_watchlist_keeps_recent_scans_and_individual_price_changes(self):
        import json
        from datetime import date, timedelta

        dates = [(date(2026, 9, 17) + timedelta(days=index)).isoformat() for index in range(90)]
        runs = [
            {"day": day, "seen": day + "T06:00:00.000000+00:00", "status": "sample",
             "total": 1000, "observed": 350, "median_price": 4_025_000, "new_count": 49,
             "change_count": 36, "detail_count": 6, "detail_error": None, "error": None}
            for day in dates
        ]
        prices = [{"seen": day + "T06:00:00.000000+00:00", "price": 1_100_000 - index * 50}
                  for index, day in enumerate(dates[-30:])]
        listings = [
            {"source": "bayut", "external_id": str(index), "title": "منزل في أبو ظبي " * 9,
             "price": prices[-1]["price"], "first_seen": dates[0], "last_seen": dates[-1],
             "prices": prices}
            for index in range(100)
        ]
        view = {"format": "sovra-housing/v1", "watches": [
            {"area": f"District {index}", "purpose": "buy", "active": 1,
             "listing_count": 1000, "runs": runs, "listings": listings}
            for index in range(12)
        ]}
        payload = compact(view)
        self.assertLessEqual(len(payload), 65536)
        preview = json.loads(payload)
        self.assertTrue(preview["preview_limited"])
        self.assertEqual(len(preview["watches"]), 12)
        for watch in preview["watches"]:
            self.assertGreaterEqual(len(watch["runs"]), 7)
            self.assertEqual(watch["runs"][-1], runs[-1])
            self.assertEqual(watch["listing_count"], 1000)
            self.assertGreaterEqual(len(watch["listings"][0]["prices"]), 2)
            self.assertEqual(watch["listings"][0]["prices"][-1], prices[-1])
        self.assertEqual(len(view["watches"][0]["listings"]), 100)
        self.assertEqual(len(view["watches"][0]["listings"][0]["prices"]), 30)


def feed_fixture(day=12, price=900_000):
    return {
        "format": "sovra-listing-feed/v1", "source": "sample-listings",
        "observed_at": at(day, 3).isoformat(),
        "coverage": [
            {"area": "Abu Dhabi", "purpose": "buy", "complete": False},
            {"area": "Al Reem Island", "purpose": "buy", "complete": True},
            {"area": "Abu Dhabi", "purpose": "rent", "complete": True},
        ],
        "listings": [
            {"id": "123", "title": "Marina apartment", "price_aed": price,
             "purpose": "buy", "areas": ["Abu Dhabi", "Al Reem Island"]}
        ],
    }


class ProviderTest(unittest.TestCase):
    def test_agency_xml_tracks_stable_ids_and_annual_rent(self):
        raw = b"""<list last_update="26-12-12 07:00:00" listing_count="2">
          <property><offering_type>RS</offering_type><reference_number>AB-1</reference_number>
            <city>Abu Dhabi</city><community>Al Reem Island</community>
            <title_en>Apartment</title_en><price>850000</price></property>
          <property><offering_type>RR</offering_type><reference_number>AB-2</reference_number>
            <city>Abu Dhabi</city><title_en>Villa</title_en>
            <price><monthly>9000</monthly><yearly>100000</yearly></price></property>
        </list>"""
        feed = parse_agency_xml(raw, at(12), "test-agency")
        self.assertEqual(feed.scan("Abu Dhabi", "rent").listings[0].price, 100000)
        self.assertEqual(feed.scan("Al Reem Island", "buy").listings[0].external_id, "AB-1")
        self.assertFalse(feed.scan("Abu Dhabi", "buy").complete)
        full_year = raw.replace(b'last_update="26-', b'last_update="2026-', 1)
        self.assertEqual(parse_agency_xml(full_year, at(12), "test-agency").observed_at, feed.observed_at)
        with self.assertRaisesRegex(FeedError, "today"):
            parse_agency_xml(raw, at(13), "test-agency")
        with self.assertRaisesRegex(FeedError, "valid XML"):
            parse_agency_xml(b'<!DOCTYPE list>\n' + raw, at(12), "test-agency")

    def test_one_file_read_covers_multiple_areas_and_preserves_empty_scope(self):
        import json

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "properties.json"
        path.write_text(json.dumps(feed_fixture()))
        feed = ListingFeed(str(path), at(12))
        self.assertFalse(feed.scan("Abu Dhabi", "buy").complete)
        path.unlink()
        self.assertEqual(feed.scan("Al Reem Island", "buy").listings[0].external_id, "123")
        self.assertTrue(feed.scan("Abu Dhabi", "rent").complete)
        self.assertEqual(feed.scan("Abu Dhabi", "rent").listings, ())
        with self.assertRaisesRegex(FeedError, "does not cover"):
            feed.scan("Dubai", "buy")

    def test_rejects_old_future_and_ambiguous_listing_data(self):
        with self.assertRaisesRegex(FeedError, "today in Abu Dhabi"):
            parse_feed(feed_fixture(), at(12, 20))
        with self.assertRaisesRegex(FeedError, "timestamp"):
            parse_feed(feed_fixture(13), at(12))
        duplicate = feed_fixture()
        duplicate["listings"].append(dict(duplicate["listings"][0], price_aed=1))
        with self.assertRaisesRegex(FeedError, "invalid coverage or listing"):
            parse_feed(duplicate, at(12))

    def test_repeat_rows_share_one_listing_per_scope(self):
        feed = feed_fixture()
        feed["listings"].append(dict(feed["listings"][0], areas=["Abu Dhabi"]))
        parsed = parse_feed(feed, at(12))
        self.assertEqual(len(parsed.scan("Abu Dhabi", "buy").listings), 1)
        self.assertEqual(len(parsed.scan("Al Reem Island", "buy").listings), 1)

    def test_keyless_feed_location(self):
        self.assertEqual(feed_location("https://example.org/listings.json"), "https://example.org/listings.json")
        for location in ("http://example.org/listings.json", "https://key@example.org/listings.json",
                         "https://example.org/listings.json#fragment"):
            with self.subTest(location=location), self.assertRaises(ValueError):
                feed_location(location)


class ScannerServiceTest(unittest.TestCase):
    def test_service_launches_keyless_standalone_scanner(self):
        self.enterContext(patch("tracker.service.sys.platform", "linux"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(root)}):
            with patch("tracker.service.subprocess.run") as systemctl:
                install(root / "data", None, PLUGIN_ID, "https://example.org/listings.json")
        unit_path = root / "systemd" / "user" / SERVICE
        unit = unit_path.read_text()
        self.assertIn('"run" "--feed" "https://example.org/listings.json"', unit)
        self.assertNotIn("LoadCredential", unit)
        self.assertEqual(systemctl.call_args.args[0], ["systemctl", "--user", "enable", "--now", SERVICE])


if __name__ == "__main__":
    unittest.main()
