#!/usr/bin/env python3
"""Open the shipped Homes page twice in headless Chromium.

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
        self.market = None
        self.calls = []
        self.tool_results = []
        self.schedule_drafts = []

    async def request(self, _source, message):
        request = json.loads(message)
        if request.get("version") != 1:
            raise AssertionError("unexpected bridge version")
        reply = {"version": 1, "request_id": request["request_id"]}
        action = request["action"]
        if action["type"] == "read_snapshot":
            return dict(reply, status="ok", value=self.snapshot)
        if action["type"] == "prepare_daily_schedule":
            self.schedule_drafts.append(copy.deepcopy(action))
            return dict(reply, status="ok", value={"review": True})
        if action["type"] == "read_tool_results":
            return dict(reply, status="ok", value=[row for row in self.tool_results if row["sequence"] > action["after"]])
        if action["type"] == "call_tool":
            self.calls.append(action)
            if isinstance(self.market, str):
                return dict(reply, status="error", message=self.market)
            return dict(reply, status="ok", value=json.dumps(self.market))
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


async def open_page(browser, host, bridge, policy, now=None, device_scale_factor=1, slow=None):
    context = await browser.new_context(
        viewport={"width": 1280, "height": 820}, device_scale_factor=device_scale_factor
    )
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
        if slow and path.endswith(slow):
            await asyncio.sleep(1)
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
    if now is not None:
        await page.clock.set_fixed_time(now)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(ORIGIN + manifest["entry"])
    return context, page, errors, unexpected


async def send(page, line):
    chat = page.locator("#housing-chat-input")
    if not await chat.is_visible():
        await page.locator("#add-home > summary").click()
    await chat.fill(line)
    await page.locator("#housing-chat-send").click()
    await expect(page.locator("#status")).to_have_text("Saved")


def market(prices, complete=True):
    return {"source": "Listint", "complete": complete, "listings": [
        {"id": str(home), "title": f"Bright home {home} with a very long agency headline and park view",
         "price": price, "beds": home % 4, "sqft": 900 + home, "kind": "Apartment",
         "place": "Al Reem Island, Marina Square, Abu Dhabi"}
        for home, price in prices.items()
    ]}


async def fits(page, where):
    """Nothing may stick out sideways, and controls in a row share one height."""
    sizes = await page.evaluate("""() => ({
      page: document.documentElement.scrollWidth, view: innerWidth,
      out: [...document.querySelectorAll("body *")].filter(item => {
        const box = item.getBoundingClientRect();
        return box.width > 1 && !item.closest(".sr-only") && (box.right > innerWidth + 1 || box.left < -1);
      }).map(item => item.id || item.className || item.tagName),
      row: [...document.querySelectorAll("#watch-area, #watch-purpose, #watch-add")]
        .map(item => Math.round(item.getBoundingClientRect().height)),
    })""")
    assert sizes["page"] <= sizes["view"], (where, sizes)
    assert not sizes["out"], (where, sizes)
    if where[1] > 320:  # Buttons may wrap their words in the narrowest pane.
        assert len(set(sizes["row"])) == 1, (where, sizes)


async def slow_second_script(browser, bridge, policy):
    """On a phone dashboard.js can arrive after the saved data. The data must still be drawn."""
    host = Host({"daily_watches": [{"area": "Abu Dhabi", "purpose": "buy", "active": True}]})
    host.market = market({1: 1_000_000, 2: 1_200_000})
    context, page, errors, _ = await open_page(browser, host, bridge, policy, slow="dashboard.js")
    try:
        await expect(page.locator("#watch-overview")).to_be_visible()
        await expect(page.locator("#market-title")).to_have_text("Abu Dhabi · for sale")
        assert not errors, errors
    finally:
        await context.close()
    print("Saved areas appear even when the second script arrives late.")


async def one_click(browser, bridge, policy, screenshot):
    """What a first-time person does: open the page, press one button, come back tomorrow."""
    host = Host()
    first = {home: 1_000_000 + home * 50_000 for home in range(1, 31)}
    host.market = market(first)
    context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
    try:
        await page.clock.set_fixed_time(datetime(2026, 12, 15, 8, tzinfo=timezone.utc))
        await expect(page.locator("#market")).to_be_hidden()
        assert await page.evaluate("window.__sovraUnsaved?.() ?? false") is False
        await page.get_by_role("button", name="Abu Dhabi", exact=True).click()
        await expect(page.locator("#market-title")).to_have_text("Abu Dhabi · for sale")
        assert host.calls[0]["name"] == "check_prices"
        assert host.calls[0]["arguments"] == {"area": "Abu Dhabi", "purpose": "buy"}
        await expect(page.locator("#market-metrics")).to_contain_text("1,775,000")
        await expect(page.locator("#market-metrics")).to_contain_text("30")
        await expect(page.locator("#price-chart")).to_be_visible()
        await expect(page.locator("#chart-note")).to_contain_text("One daily price recorded")
        await expect(page.locator("#chart-range")).to_be_hidden()
        await expect(page.locator("#snapshot-status")).to_contain_text("Checked today on Listint")
        await expect(page.locator("#market-listings > li")).to_have_count(12)
        await page.get_by_role("button", name="Show more homes").click()
        await expect(page.locator("#market-listings > li")).to_have_count(24)
        await page.locator("#listing-sort").select_option("low")
        await expect(page.locator("#market-listings > li").first).to_contain_text("1,050,000")
        await page.locator("#market-listings button").first.click()
        await expect(page.locator("#properties")).to_contain_text("1,050,000")
        await expect(page.locator("#market-listings button").first).to_have_text("Saved")
        # Everything is saved at once, so leaving never needs a warning.
        assert await page.evaluate("window.__sovraUnsaved?.() ?? false") is False

        # Nothing listed there: say so, and do not follow an empty area.
        host.market = market({})
        await page.locator("#watch-area").fill("Atlantis")
        await page.locator("#watch-add").click()
        await expect(page.locator("#watch-status")).to_contain_text("lists no homes for sale in Atlantis")
        assert len(host.value["daily_watches"]) == 1
        host.market = "Listint could not be reached. Check the internet connection and try again."
        await page.locator("#watch-add").click()
        await expect(page.locator("#watch-status")).to_contain_text("Check the internet connection")
        await expect(page.locator("#watch-area")).to_have_value("Atlantis")
        await expect(page.locator("#market-title")).to_have_text("Abu Dhabi · for sale")
        assert not errors, errors
        assert not unexpected, unexpected
    finally:
        await context.close()

    first.pop(2)
    first[1] = 990_000
    first[40] = 4_000_000
    host.market = market(first)
    calls = len(host.calls)
    context, page, errors, unexpected = await open_page(browser, host, bridge, policy, datetime(2026, 12, 16, 8, tzinfo=timezone.utc), device_scale_factor=17 / 12)
    try:
        # A new day: opening the page is enough.
        await expect(page.locator("#scan-history li")).to_have_count(2)
        assert len(host.calls) == calls + 1
        metrics = page.locator("#market-metrics div")
        await expect(metrics.filter(has_text="New since")).to_contain_text("1")
        await expect(metrics.filter(has_text="Changed price")).to_contain_text("1")
        await expect(page.locator("#price-chart")).to_be_visible()
        home = page.locator("#market-listings > li").first
        await expect(home).to_contain_text("Down AED 60,000")
        await expect(page.locator("#properties")).to_contain_text("1,050,000")
        dark = {"--sovra-background": "#111216", "--sovra-foreground": "#f2f5fa", "--sovra-muted": "#24242c",
                "--sovra-muted-foreground": "#a5a8b4", "--sovra-border": "#2b2c33", "--sovra-primary": "#7c3aed",
                "--sovra-primary-foreground": "#ffffff", "--sovra-chart-one": "#7c3aed",
                "--sovra-positive": "#4ade80", "--sovra-negative": "#f87171"}
        for size in (16, 32):
            await page.evaluate("theme => window.__sovraTheme(theme)", {
                "font_size": size, "dark": True, "reduce_motion": True, "pixel_ratio": 17 / 12, "colors": dark})
            assert abs(await page.evaluate("devicePixelRatio") - 17 / 12) < 0.001
            for width, height in ((320, 480), (560, 420), (900, 700), (1400, 900), (3000, 1200)):
                await page.set_viewport_size({"width": width, "height": height})
                await fits(page, (size, width))
                await page.screenshot(path=str(screenshot.with_name(f"one-click-{size}-{width}.png")), full_page=True)
        await page.get_by_role("button", name="Remove", exact=True).click()
        await page.get_by_role("button", name="Remove and forget its history?").click()
        await expect(page.locator("#market")).to_be_hidden()
        assert host.value["price_checks"] == {}
        assert not errors, errors
        assert not unexpected, unexpected
    finally:
        await context.close()
    print("One click checks prices, a new day checks by itself, and every width fits.")


async def daily_schedule_form(browser, bridge, policy):
    host = Host()
    context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
    try:
        await page.locator("#watch-area").fill("Track Saadiyat Island for rent daily")
        await page.locator("#watch-area").press("Enter")
        await expect(page.locator("#status")).to_have_text("Saved")
        await page.wait_for_function("document.querySelector('#market-title').textContent.includes('Saadiyat Island')")
        assert host.value["daily_watches"] == [{"area": "Saadiyat Island", "purpose": "rent", "active": True}]
        assert host.schedule_drafts == [{
            "type": "prepare_daily_schedule", "name": "Saadiyat Island rent prices",
            "tool": "check_prices", "arguments": {"area": "Saadiyat Island", "purpose": "rent"},
        }]
        assert not host.calls
        assert not errors, errors
        assert not unexpected, unexpected
    finally:
        await context.close()


async def scheduled_history(browser, bridge, policy):
    area = "Saadiyat Island"
    active = {"area": area, "purpose": "buy", "active": True}
    second = {"area": "Yas Island", "purpose": "rent", "active": True}
    host = Host({"daily_watches": [active, second]})
    end = datetime(2026, 12, 16, 9, tzinfo=timezone.utc)
    for sequence, day, price in [(1, 15, 1_700_000), (2, 16, 1_600_000)]:
        host.tool_results.append({
            "sequence": sequence, "tool": "check_prices",
            "arguments": {"area": area, "purpose": "buy"},
            "finished_ms": int(end.replace(day=day).timestamp() * 1000),
            "output": market({3750: price}),
        })
    host.tool_results.append({
        "sequence": 3, "tool": "check_prices",
        "arguments": {"area": second["area"], "purpose": second["purpose"]},
        "finished_ms": int(end.timestamp() * 1000),
        "output": market({3750: 120_000}),
    })
    for _ in range(2):
        context, page, errors, unexpected = await open_page(browser, host, bridge, policy, end)
        try:
            await expect(page.locator("#scan-history li")).to_have_count(2)
            await expect(page.locator("#price-chart")).to_be_visible()
            await expect(page.locator("#market-listings > li")).to_have_count(1)
            await expect(page.locator("#market-listings > li").first).to_contain_text("Down AED 100,000")
            yas = page.get_by_role("button", name=re.compile("Yas Island · to rent"))
            saadiyat = page.get_by_role("button", name=re.compile("Saadiyat Island · for sale"))
            await expect(yas).to_contain_text("120,000")
            await expect(saadiyat).to_contain_text("1,600,000")
            await yas.click()
            await expect(yas).to_have_attribute("aria-pressed", "true")
            await expect(page.locator("#market-title")).to_have_text("Yas Island · to rent")
            await expect(page.locator("#scan-history li")).to_have_count(1)
            await expect(page.locator("#market-listings > li").first).to_contain_text("120,000")
            await saadiyat.click()
            await expect(page.locator("#market-listings > li").first).to_contain_text("Down AED 100,000")
            assert host.value["tool_result_sequence"] == 3
            assert not host.calls
            assert not errors, errors
            assert not unexpected, unexpected
        finally:
            await context.close()
    assert len(host.writes) == 1
    print("Two tracked areas kept separate history after reopening twice. Saadiyat showed two chart points and one home with its price change.")


async def run(log_dir, screenshot):
    harness = Path(os.environ.get("SOVRA_HARNESS", DEFAULT_HARNESS))
    bridge, policy = bridge_and_policy(harness)
    log_dir.mkdir(parents=True, exist_ok=True)
    lines = []

    def record(text):
        lines.append(text)
        print(text, flush=True)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            await slow_second_script(browser, bridge, policy)
            await one_click(browser, bridge, policy, screenshot)
            if "prepareDailySchedule" in bridge:
                await daily_schedule_form(browser, bridge, policy)
            if "readToolResults" in bridge:
                await scheduled_history(browser, bridge, policy)
            if "readSnapshot" not in bridge:
                print("Skipped scheduled results and saved scan files: this Sovra does not share them with pages.")
                return
            host = Host()
            context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
            try:
                await expect(page.locator("#status")).to_have_text("")
                await send(page, "save property Oak Cottage in Riverside at 420000")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("Oak Cottage")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("Riverside")
                await expect(page.locator("#housing-property-oak-cottage")).to_contain_text("420,000")
                # A home typed but not added is work Sovra must ask about before leaving.
                field = page.locator("#housing-chat-input")
                assert await page.evaluate("window.__sovraUnsaved()") is False
                await field.evaluate("node => { node.closest('details').open = true }")
                await field.fill("save property Elm")
                assert await page.evaluate("window.__sovraUnsaved()") is True
                await field.fill("")
                assert await page.evaluate("window.__sovraUnsaved()") is False
                await send(page, "recommend")
                recommendation = await page.locator("#housing-recommendation").inner_text()
                assert "Oak Cottage" in recommendation, recommendation
                assert "420,000" in recommendation, recommendation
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
                await expect(page.locator("#status")).to_have_text("")
                await expect(page.locator("#housing-chat-input")).to_have_value("")
                await send(page, "track Abu Dhabi daily")
                await expect(page.locator("#watch-list button")).to_contain_text(["Abu Dhabi · for sale"])
                await expect(page.locator("#snapshot-status")).to_contain_text("Not checked yet")
                property_text = await page.locator("#housing-property-oak-cottage").inner_text()
                recommendation = await page.locator("#housing-recommendation").inner_text()
                assert "Oak Cottage" in property_text, property_text
                assert "420,000" in property_text, property_text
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
            host.market = "Listint could not be reached."
            context, page, errors, unexpected = await open_page(browser, host, bridge, policy)
            try:
                await expect(page.locator("#snapshot-status")).to_contain_text("every home listed")
                await expect(page.locator("#market-listings > li")).to_have_count(3)
                await expect(page.locator("#market-metrics")).to_contain_text("1,530,000")
                await expect(page.locator("#scan-history li")).to_have_count(4)
                await expect(page.locator("#scan-history li").filter(has_text="Part of the homes")).to_have_count(1)
                item = page.locator("#market-listings > li").filter(has_text="Al Reem Island")
                await item.get_by_text("Price history").click()
                await expect(item.locator("ol li")).to_have_count(3)
                await expect(item).to_contain_text("1,090,000")
                await expect(item).to_contain_text("1,200,000")
                await page.locator("#listing-filter").fill("984001")
                await expect(page.locator("#market-listings > li")).to_have_count(1)
                await page.locator("#listing-filter").clear()
                await page.locator("#scan-history").locator("..").locator("summary").click()
                await page.screenshot(path=str(screenshot), full_page=True)

                await page.clock.set_fixed_time(datetime(2026, 12, 15, 20, 30, tzinfo=timezone.utc))
                host.snapshot["updated_at"] = "2026-12-15T20:30:00+00:00"
                await page.get_by_role("button", name="Check again", exact=True).click()
                await expect(page.locator("#snapshot-status")).not_to_contain_text("daily scan is missing")
                await page.clock.set_fixed_time(datetime(2026, 12, 15, 21, 5, tzinfo=timezone.utc))
                host.snapshot["updated_at"] = "2026-12-15T21:05:00+00:00"
                await page.get_by_role("button", name="Check again", exact=True).click()
                await expect(page.locator("#snapshot-status")).to_contain_text("A daily scan is missing.")
                await expect(page.locator("#snapshot-status")).not_to_contain_text("No recent update")
                await expect(page.locator("#scan-history")).to_be_visible()
                await page.clock.set_fixed_time(datetime(2026, 12, 15, 22, 5, tzinfo=timezone.utc))
                await page.get_by_role("button", name="Check again", exact=True).click()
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
                await page.get_by_role("button", name="Pause", exact=True).click()
                await expect(page.get_by_role("button", name="Resume")).to_be_visible()
                await expect(page.locator("#snapshot-status")).to_contain_text("Paused.")
                assert host.value["daily_watches"][0]["active"] is False
                host.revision += 1
                host.value["area_values"] = [{"area": "Al Raha", "value": 750_000}]
                await page.get_by_role("button", name="Resume").click()
                await expect(page.locator("#housing-retry")).to_be_visible()
                await page.locator("#housing-retry").click()
                await expect(page.locator("#housing-retry")).to_be_hidden()
                assert host.value["daily_watches"][0]["active"] is True
                assert host.value["area_values"][0]["area"] == "Al Raha"
                refreshed = copy.deepcopy(host.snapshot)
                refreshed["watches"][0]["runs"][-1].update(status="failed", error="Provider unavailable.")
                host.snapshot = refreshed
                await page.get_by_role("button", name="Check again", exact=True).click()
                await expect(page.locator("#snapshot-status")).to_contain_text("Provider unavailable.")
                await expect(page.locator("#market-listings > li")).to_have_count(3)
                await page.locator("#collector-help summary").click()
                await page.locator("#snapshot-import").set_input_files(log_dir / "housing-snapshot.json")
                await expect(page.locator("#snapshot-status")).to_contain_text("Opened from a file.")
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
