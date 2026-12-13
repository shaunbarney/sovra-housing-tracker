#!/usr/bin/env python3
"""Open the shipped Homes page twice in headless Chrome.

The host only stores JSON. Match and recommendation stay in workspace/app.js.
Requests are intercepted. Nothing is loaded from a listing site.
"""

import argparse
import asyncio
import copy
import json
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright, expect

PLUGIN = Path(__file__).resolve().parents[1]
DEFAULT_HARNESS = Path("/Users/shaunbarney/Developer/SovraHarnessRust")
ORIGIN = "http://sovra-workspace.s17/"


class Host:
    def __init__(self, value=None):
        self.value = copy.deepcopy(value or {})
        self.revision = 0
        self.writes = []

    async def request(self, _source, message):
        request = json.loads(message)
        if request.get("version") != 1:
            raise AssertionError("unexpected bridge version")
        reply = {"version": 1, "request_id": request["request_id"]}
        action = request["action"]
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
                property_text = await page.locator("#housing-property-oak-cottage").inner_text()
                recommendation = await page.locator("#housing-recommendation").inner_text()
                assert "Oak Cottage" in property_text, property_text
                assert "420000" in property_text, property_text
                assert "Oak Cottage" in recommendation, recommendation
                assert host.revision == 2
                record("run 2 reloaded Oak Cottage without typing")
                record(property_text)
                record(recommendation.replace("\n", " "))
                await page.screenshot(path=str(screenshot), full_page=True)
                assert not errors, errors
                assert not unexpected, unexpected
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
