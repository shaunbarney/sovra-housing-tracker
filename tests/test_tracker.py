from datetime import datetime, timezone
from email.message import Message
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from tracker.__main__ import refresh
from tracker.companion import PLUGIN_ID, compact, plugin_enabled, sync_watches
from tracker.provider import Bayut, FeedError, Listing, ListingUnavailable, Scan, retry_delay
from tracker.service import SERVICE, install
from tracker.store import open_store, scanner_lock, snapshot, track


class FixtureFeed:
    def __init__(self):
        self.calls = []
        self.detail_calls = []
        self.detail_result = ListingUnavailable("Not available.")
        self.result = Scan("bayut", (Listing("123", "Marina apartment", 900_000),), 1, True)

    def scan(self, area, purpose):
        self.calls.append((area, purpose))
        if isinstance(self.result, FeedError):
            raise self.result
        return self.result

    def details(self, external_id, purpose):
        self.detail_calls.append((external_id, purpose))
        if isinstance(self.detail_result, FeedError):
            raise self.detail_result
        return self.detail_result


def at(day, hour=4):
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


class TrackingTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(folder)
        self.db = self.enterContext(open_store(self.folder / "housing.sqlite3"))
        self.feed = FixtureFeed()

    def refresh(self, now, detail_limit=0):
        return refresh(self.db, self.feed, now, lambda _: None, detail_limit)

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

    def test_earlier_listings_rechecked_without_distorting_the_sample_median(self):
        track(self.db, "Abu Dhabi", "buy")
        self.refresh(at(12))
        self.feed.result = Scan("bayut", (Listing("456", "Island villa", 2_000_000),), 800, False)
        self.feed.detail_result = Listing("123", "Marina apartment", 850_000)
        self.refresh(at(13), detail_limit=1)
        self.refresh(at(13), detail_limit=1)
        watch = snapshot(self.db)["watches"][0]
        self.assertEqual(self.feed.detail_calls, [("123", "buy")])
        self.assertEqual(watch["runs"][-1]["detail_count"], 1)
        self.assertEqual(watch["runs"][-1]["median_price"], 2_000_000)
        apartment = next(listing for listing in watch["listings"] if listing["external_id"] == "123")
        self.assertEqual([p["price"] for p in apartment["prices"]], [900_000, 850_000])
        self.feed.detail_result = ListingUnavailable("Unavailable")
        self.refresh(at(14), detail_limit=1)
        watch = snapshot(self.db)["watches"][0]
        self.assertEqual(watch["listing_count"], 2)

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


class FixtureBayut(Bayut):
    def __init__(self, pages, max_pages=10):
        self.pages = pages
        self.max_pages = max_pages

    def page(self, area, purpose, number):
        return {"success": True, "platform": "other", "data": self.pages[number - 1]}


def source_page(number, pages, count, prices):
    return {"page": number, "totalPages": pages, "total": count, "properties": [
        {"externalID": identity, "title": "Abu Dhabi home", "price": price, "rentFrequency": "yearly"}
        for identity, price in prices
    ]}


class ProviderTest(unittest.TestCase):
    def test_provider_requests_share_the_rate_limit_across_areas_and_detail_checks(self):
        provider = Bayut("fixture-key")
        headers = Message()
        headers["Retry-After"] = "120"
        rate_limited = HTTPError("https://example.invalid", 429, "Limit", headers, None)
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"success":true}'
        provider.opener.open = Mock(side_effect=[rate_limited, response])

        with patch("tracker.provider.time.monotonic", return_value=1000):
            with self.assertRaisesRegex(FeedError, "rate limit"):
                provider.page("Abu Dhabi", "buy", 1)
        with patch("tracker.provider.time.monotonic", return_value=1119):
            with self.assertRaisesRegex(FeedError, "rate limit"):
                provider.page("Dubai", "rent", 1)
            with self.assertRaisesRegex(FeedError, "rate limit"):
                provider.details("123", "buy")
        self.assertEqual(provider.opener.open.call_count, 1)
        with patch("tracker.provider.time.monotonic", return_value=1120):
            self.assertEqual(provider.page("Dubai", "rent", 1), {"success": True})
        self.assertEqual(provider.opener.open.call_count, 2)

    def test_retry_after_accepts_http_dates_and_falls_back_for_bad_headers(self):
        self.assertEqual(retry_delay("Sat, 12 Dec 2026 04:10:00 GMT", at(12)), 600)
        self.assertEqual(retry_delay("unexpected", at(12)), 900)

    def test_overlap_across_pages_is_deduplicated_and_coverage_is_a_sample(self):
        provider = FixtureBayut([
            source_page(1, 2, 4, [("1", 100), ("2", 200)]),
            source_page(2, 2, 4, [("2", 200), ("3", 300)]),
        ])
        scan = provider.scan("Abu Dhabi", "buy")
        self.assertFalse(scan.complete)
        self.assertEqual([item.external_id for item in scan.listings], ["1", "2", "3"])

    def test_price_conflict_and_missing_id_cannot_be_saved_as_observations(self):
        conflict = FixtureBayut([
            source_page(1, 2, 2, [("1", 100)]),
            source_page(2, 2, 2, [("1", 200)]),
        ])
        missing = FixtureBayut([source_page(1, 1, 1, [(None, 100)])])
        with self.assertRaisesRegex(FeedError, "changed price"):
            conflict.scan("Abu Dhabi", "buy")
        with self.assertRaisesRegex(FeedError, "stable Bayut ID"):
            missing.scan("Abu Dhabi", "buy")

    def test_empty_is_complete_but_a_page_limit_is_a_sample(self):
        empty = FixtureBayut([source_page(1, 0, 0, [])]).scan("Abu Dhabi", "rent")
        limited = FixtureBayut([source_page(1, 2, 2, [("1", 100)])], max_pages=1).scan("Abu Dhabi", "rent")
        self.assertTrue(empty.complete)
        self.assertEqual(empty.listings, ())
        self.assertFalse(limited.complete)


class ScannerServiceTest(unittest.TestCase):
    def test_replacing_a_key_restarts_the_scanner_and_preserves_history(self):
        self.enterContext(patch("tracker.service.sys.platform", "linux"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app, data = root / "app", root / "data"
        (app / "plugins").mkdir(parents=True)
        calls = []

        def run(command, check, input=None):
            self.assertTrue(check)
            calls.append(command)
            if command[0] == "systemd-creds":
                Path(command[-1]).write_bytes(b"encrypted:" + input)

        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(root), "SOVRA_HOUSING_API_KEY": "old-key"}):
            with patch("tracker.service.subprocess.run", side_effect=run):
                install(data, app, PLUGIN_ID, 10, 6)
                encrypted = data / "housing-api-key.cred"
                self.assertEqual(encrypted.read_bytes(), b"encrypted:old-key")
                database = data / "housing.sqlite3"
                database.write_bytes(b"existing listing history")
                with patch.dict(os.environ, {"SOVRA_HOUSING_API_KEY": "new-key"}):
                    install(data, app, PLUGIN_ID, 10, 6, replace_key=True)
            self.assertEqual(calls[-1], ["systemctl", "--user", "restart", SERVICE])
            self.assertEqual(encrypted.read_bytes(), b"encrypted:new-key")
            self.assertEqual(database.read_bytes(), b"existing listing history")
            with patch("tracker.service.subprocess.run", side_effect=subprocess.CalledProcessError(1, "systemd-creds")):
                with self.assertRaises(subprocess.CalledProcessError):
                    install(data, app, PLUGIN_ID, 10, 6, replace_key=True)
            self.assertEqual(encrypted.read_bytes(), b"encrypted:new-key")


if __name__ == "__main__":
    unittest.main()
