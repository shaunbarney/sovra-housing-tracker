#!/usr/bin/env python3
"""Open the shipped Homes page twice in headless Chrome.

The host stores workspace JSON and serves snapshots produced by the collector.
Requests are intercepted. Nothing is loaded from a listing site.
"""

import argparse
import asyncio
import copy
from datetime import datetime, timezone
import json
import os
import re
import sys
from pathlib import Path

from playwright.async_api import async_playwright, expect

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN))
from tracker.__main__ import refresh, write_snapshot
from tracker.companion import paths, sync_watches
from tracker.provider import Listing, Scan
from tracker.store import open_store

DEFAULT_HARNESS = PLUGIN.parent / "SovraHarness"
ORIGIN = "http://sovra-workspace.s17/"


class Host:
    def __init__(self, value=None):
        self.value = copy.deepcopy(value or {})
        self.revision = 0
        self.writes = []
        self.snapshot = None

    async def request(self, _source, message):
        request = json.loads(message)
        if request.get("version") != 1:
            raise AssertionError("unexpected bridge version")
        reply = {"version": 1, "request_id": request["request_id"]}
        action = request["action"]
        if action["type"] == "read_snapshot":
            return dict(reply, status="ok", value=self.snapshot)
        if action["type"] == "save_state":
            if action["expected_revision"] != self.revision:
                return dict(reply, status="error", message="This workspace changed elsewhere.")
            self.value = copy.deepcopy(action["value"])
            self.writes.append(copy.deepcopy(self.value))
            self.revision += 1
        elif action["type"] != "read_state":
            raise AssertionError(f"unexpected action {action['type']}")
        return dict(reply, status="ok", value={"revision": self.revision, "value": self.value})


def bridge_and_policy(harness):
    bridge = (harness / "crates/sovra-core/src/plugins/workspace/bridge.js").read_text()
    source = (harness / "crates/sovra-core/src/plugins/workspace.rs").read_text()
    policy = re.search(r'pub const WORKSPACE_POLICY: &str = "([^"]+)";', source).group(1)
    return bridge, policy


async def open_page(browser, host, bridge, policy):
    context = await browser.new_context(viewport={"width": 1280, "height": 820})
    context.set_default_timeout(8000)
    await context.expose_binding("__testHost", host.request)
    await context.add_init_script(
        "window.ipc = { postMessage(message) { "
        "window.__testHost(message).then(reply => window.__sovraReceive(reply)); } };\n"
        + bridge
    )
    manifest = json.loads((PLUGIN / "sovra-workspace.json").read_text())
    unexpected = []

    async def serve(route):
        path = route.request.url.removeprefix(ORIGIN)
        if not route.request.url.startswith(ORIGIN) or path not in manifest["assets"]:
            unexpected.append(route.request.url)
            await route.abort()
            return
        mime = {".html": "text/html", ".css": "text/css", ".js": "text/javascript"}
        await route.fulfill(
            body=(PLUGIN / path).read_bytes(),
            headers={
                "Content-Type": mime[Path(path).suffix] + "; charset=utf-8",
                "Content-Security-Policy": policy,
                "Access-Control-Allow-Origin": "*",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            },
        )

    await context.route("**/*", serve)
    page = await context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(ORIGIN + manifest["entry"])
    return context, page, errors, unexpected


async def send(page, line):
    chat = page.locator("#housing-chat-input")
    await chat.fill(line)
    await page.locator("#housing-chat-send").click()
    await expect(page.locator("#status")).to_have_text("Saved on this computer.")


async def run(log_dir, screenshot):
    harness = Path(os.environ.get("SOVRA_HARNESS", DEFAULT_HARNESS))
    bridge, policy = bridge_and_policy(harness)
    log_dir.mkdir(parents=True, exist_ok=True)
    lines = []

    def record(text):
        lines.append(text)
        print(text, flush=True)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True)
        try:
            host = Host()
            context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
            try:
                await expect(page.locator("#status")).to_have_text("Ready.")
                await expect(page.locator("#housing-chat-input")).to_be_visible()
                await send(page, "save property Oak Cottage in Riverside at 420000")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("Oak Cottage")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("Riverside")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("420000")
                await send(page, "recommend")
                recommendation = await page.locator("#housing-recommendation").inner_text()
                assert "Oak Cottage" in recommendation, recommendation
                assert "420000" in recommendation, recommendation
                assert host.value["properties"][0]["name"] == "Oak Cottage"
                assert host.value["recommendation"]["subject"] == "Oak Cottage"
                record("run 1 chat saved Oak Cottage and recommended it")
                record(recommendation.replace("\n", " "))
                record("saved " + json.dumps(host.value, sort_keys=True))
                assert not errors, errors
                assert not unexpected, unexpected
            finally:
                await context.close()

            context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
            try:
                await expect(page.locator("#status")).to_have_text("Ready.")
                await expect(page.locator("#housing-chat-input")).to_be_visible()
                await expect(page.locator("#housing-chat-input")).to_have_value("")
                await send(page, "track Abu Dhabi daily")
                await expect(page.locator("#watch-select option")).to_have_text("Abu Dhabi · for sale")
                await expect(page.locator("#snapshot-status")).to_contain_text("Waiting for the first scan")
                property_text = await page.locator("#housing-property-oak-cottage").inner_text()
                recommendation = await page.locator("#housing-recommendation").inner_text()
                assert "Oak Cottage" in property_text, property_text
                assert "420000" in property_text, property_text
                assert "Oak Cottage" in recommendation, recommendation
                assert host.revision == 3
                record("run 2 reloaded Oak Cottage without typing")
                record(property_text)
                record(recommendation.replace("\n", " "))

                assert not errors, errors
                assert not unexpected, unexpected
            finally:
                await context.close()

            fixture = log_dir / "app"
            (fixture / "plugins").mkdir(parents=True, exist_ok=True)
            state_path, companion_path = paths(fixture, "io.github.shaunbarney.sovra-housing-tracker")
            state_path.write_text(json.dumps({"revision": host.revision, "value": host.value}))

            class Feed:
                price = 1_200_000
                market = 1_450_000
                complete = True

                def scan(self, area, purpose):
                    assert (area, purpose) == ("Abu Dhabi", "buy")
                    return Scan("bayut", (
                        Listing("984001", "Two-bedroom apartment on Al Reem Island", self.price),
                        Listing("984002", "Villa in Khalifa City", 2_450_000),
                        Listing("984003", "Waterfront apartment on Yas Island", self.market),
                    ), 3 if self.complete else 14, self.complete)

            database = log_dir / "housing.sqlite3"
            database.unlink(missing_ok=True)
            feed = Feed()
            with open_store(database) as db:
                sync_watches(db, state_path)
                assert refresh(db, feed, datetime(2026, 12, 12, 7, tzinfo=timezone.utc))
                assert refresh(db, feed, datetime(2026, 12, 13, 7, tzinfo=timezone.utc))
                feed.price = 1_150_000
                feed.market = 1_410_000
                feed.complete = False
                assert refresh(db, feed, datetime(2026, 12, 14, 7, tzinfo=timezone.utc))
                feed.price = 1_090_000
                feed.market = 1_530_000
                feed.complete = True
                assert refresh(db, feed, datetime(2026, 12, 15, 7, tzinfo=timezone.utc))
                write_snapshot(db, log_dir / "housing-snapshot.json", companion_path)
            host.snapshot = json.loads(companion_path.read_text())
            context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
            try:
                await expect(page.locator("#snapshot-status")).to_contain_text("Complete source scan")
                await expect(page.locator("#market-listings > li")).to_have_count(3)
                await expect(page.locator("#market-metrics")).to_contain_text("1,530,000")
                await expect(page.locator("#scan-history li")).to_have_count(4)
                await expect(page.locator("#scan-history li").filter(has_text="Sample")).to_have_count(1)
                item = page.locator("#market-listings > li").filter(has_text="Al Reem Island")
                await item.get_by_text("Price history").click()
                await expect(item.locator("ol li")).to_have_count(3)
                await expect(item).to_contain_text("1,090,000")
                await expect(item).to_contain_text("1,200,000")
                await page.locator("#listing-filter").fill("984001")
                await expect(page.locator("#market-listings > li")).to_have_count(1)
                await page.locator("#listing-filter").clear()
                await page.locator("#saved-book summary").first.click()
                await page.locator("#scan-history").locator("..").locator("summary").click()
                await page.screenshot(path=str(screenshot), full_page=True)

                await page.clock.set_fixed_time(datetime(2026, 12, 15, 20, 30, tzinfo=timezone.utc))
                host.snapshot["updated_at"] = "2026-12-15T20:30:00+00:00"
                await page.get_by_role("button", name="Refresh", exact=True).click()
                await expect(page.locator("#snapshot-status")).not_to_contain_text("scheduled daily scan is missing")
                await page.clock.set_fixed_time(datetime(2026, 12, 15, 21, 5, tzinfo=timezone.utc))
                host.snapshot["updated_at"] = "2026-12-15T21:05:00+00:00"
                await page.get_by_role("button", name="Refresh", exact=True).click()
                await expect(page.locator("#snapshot-status")).to_contain_text("A scheduled daily scan is missing.")
                await expect(page.locator("#snapshot-status")).not_to_contain_text("No recent update")
                await expect(page.locator("#scan-history")).to_be_visible()
                await page.clock.set_fixed_time(datetime(2026, 12, 15, 22, 5, tzinfo=timezone.utc))
                await page.get_by_role("button", name="Refresh", exact=True).click()
                await expect(page.locator("#snapshot-status")).to_contain_text("No recent update from the scanner.")

                await page.set_viewport_size({"width": 375, "height": 760})
                await page.evaluate("""() => window.__sovraTheme({
                  font_size: 24, dark: true, reduce_motion: true,
                  colors: { '--sovra-background': '#181d26', '--sovra-foreground': '#f2f5fa',
                    '--sovra-muted': '#262f3f', '--sovra-muted-foreground': '#b4c1d3',
                    '--sovra-border': '#55647b', '--sovra-primary': '#99c2fa',
                    '--sovra-primary-foreground': '#16223a', '--sovra-chart-one': '#99c2fa' }
                })""")
                assert await page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                await page.get_by_role("button", name="Pause tracking").click()
                await expect(page.get_by_role("button", name="Resume tracking")).to_be_visible()
                await expect(page.locator("#snapshot-status")).to_contain_text("Tracking paused")
                assert host.value["daily_watches"][0]["active"] is False
                host.revision += 1
                host.value["area_values"] = [{"area": "Al Raha", "value": 750_000}]
                await page.get_by_role("button", name="Resume tracking").click()
                await expect(page.locator("#housing-retry")).to_be_visible()
                await page.locator("#housing-retry").click()
                await expect(page.locator("#housing-retry")).to_be_hidden()
                assert host.value["daily_watches"][0]["active"] is True
                assert host.value["area_values"][0]["area"] == "Al Raha"
                refreshed = copy.deepcopy(host.snapshot)
                refreshed["watches"][0]["runs"][-1].update(status="failed", error="Provider unavailable.")
                host.snapshot = refreshed
                await page.get_by_role("button", name="Refresh", exact=True).click()
                await expect(page.locator("#snapshot-status")).to_contain_text("Provider unavailable.")
                await expect(page.locator("#market-listings > li")).to_have_count(3)
                await page.locator("#collector-help summary").click()
                await page.locator("#snapshot-import").set_input_files(log_dir / "housing-snapshot.json")
                await expect(page.locator("#snapshot-status")).to_contain_text("Opened from a saved snapshot.")
                assert not errors, errors
                assert not unexpected, unexpected
                print("Fixture scans while closed, price history, filtering, pause and 375 px dark layout verified.")
            finally:
                await context.close()
        finally:
            await browser.close()
    (log_dir / "housing-page-1.log").write_text(lines[0] + "\n" + lines[1] + "\n" + lines[2] + "\n")
    (log_dir / "housing-page-2.log").write_text(lines[3] + "\n" + lines[4] + "\n" + lines[5] + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log-dir", type=Path, required=True)
    parser.add_argument("--screenshot", type=Path, required=True)
    args = parser.parse_args()
    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(run(args.log_dir, args.screenshot))


if __name__ == "__main__":
    main()
