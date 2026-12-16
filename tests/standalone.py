"""Exercise the actual free-software dashboard and keyless scanner together."""

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tracker.__main__ import refresh
from tracker.companion import sync_watches
from tracker.provider import ListingFeed
from tracker.store import open_store


def write_feed(path, now, price):
    path.write_text(json.dumps({
        "format": "sovra-listing-feed/v1",
        "source": "fixture-source",
        "observed_at": now.isoformat(),
        "coverage": [{"area": "Abu Dhabi", "purpose": "buy", "complete": True}],
        "listings": [{
            "id": "1234", "title": "Marina apartment", "price_aed": price,
            "purpose": "buy", "areas": ["Abu Dhabi"],
        }],
    }))


async def run(screenshot):
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        base = [sys.executable, "-m", "tracker", "--data", str(folder)]
        server = await asyncio.create_subprocess_exec(
            *base, "serve", "--port", "0", cwd=ROOT, stdout=asyncio.subprocess.PIPE,
        )
        try:
            line = await asyncio.wait_for(server.stdout.readline(), timeout=10)
            url = line.decode().strip().removeprefix("Housing dashboard at ")
            assert url.startswith("http://127.0.0.1:")
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    await page.goto(url)
                    await page.locator("#add-home > summary").click()
                    await page.locator("#housing-chat-input").fill("Track Abu Dhabi daily")
                    await page.locator("#housing-chat-send").click()
                    await expect(page.locator("#status")).to_have_text("Saved")
                    await expect(page.locator("#snapshot-status")).to_contain_text("Waiting for the first scan")
                    await page.close()

                    now = datetime.now(timezone.utc)
                    yesterday = now - timedelta(days=1)
                    feed = folder / "listings.json"
                    write_feed(feed, yesterday, 900_000)
                    with open_store(folder / "housing.sqlite3") as db:
                        sync_watches(db, folder / "dashboard-state.json")
                        assert refresh(db, ListingFeed(str(feed), yesterday), yesterday)
                    write_feed(feed, now, 850_000)
                    for _ in range(2):
                        scan = await asyncio.create_subprocess_exec(*base, "scan", "--feed", str(feed), cwd=ROOT)
                        assert await asyncio.wait_for(scan.wait(), timeout=10) == 0

                    page = await browser.new_page()
                    await page.goto(url)
                    await expect(page.locator("#snapshot-status")).to_contain_text("every home listed")
                    listing = page.locator("#market-listings > li")
                    await expect(listing).to_have_count(1)
                    await expect(listing).to_contain_text("850,000")
                    await listing.get_by_text("Price history").click()
                    await expect(listing.locator("ol li")).to_have_count(2)
                    await expect(listing).to_contain_text("900,000")
                    await expect(page.locator("#market-metrics")).to_contain_text("Changed price")
                    if screenshot:
                        screenshot.parent.mkdir(parents=True, exist_ok=True)
                        await page.screenshot(path=str(screenshot), full_page=True)
                finally:
                    await browser.close()
        finally:
            if server.returncode is None:
                server.terminate()
                await server.wait()
    print("Standalone Chromium dashboard, daily scanner, deduplication and saved price changes verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot", type=Path)
    asyncio.run(run(parser.parse_args().screenshot))
