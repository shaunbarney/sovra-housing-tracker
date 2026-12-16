"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const sourcePath = path.join(__dirname, "..", "workspace", "app.js");
const source = fs.readFileSync(sourcePath, "utf8");

function loadHousing() {
  assert.equal(source.includes("require("), false);
  assert.equal(source.includes("module"), false);
  const sandbox = { window: {}, console };
  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: sourcePath });
  const api = sandbox.window.SovraHousing;
  assert.equal(typeof api.apply, "function");
  assert.equal(typeof api.loadBook, "function");
  assert.equal(typeof api.matchingProperties, "function");
  assert.equal(typeof api.recommendationFor, "function");
  return api;
}

test("a saved property and area value reload with the same identity, area, and values", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  api.apply(book, "save property Oak Cottage in Riverside at 420000");
  api.apply(book, "save area Riverside value 450000");
  const stored = JSON.parse(JSON.stringify(book));
  const loaded = api.loadBook(stored);
  assert.equal(loaded.properties.length, 1);
  assert.equal(loaded.properties[0].id, "oak-cottage");
  assert.equal(loaded.properties[0].name, "Oak Cottage");
  assert.equal(loaded.properties[0].area, "Riverside");
  assert.equal(loaded.properties[0].value, 420000);
  assert.equal(loaded.area_values.length, 1);
  assert.equal(loaded.area_values[0].id, "riverside");
  assert.equal(loaded.area_values[0].area, "Riverside");
  assert.equal(loaded.area_values[0].value, 450000);
});

test("the match list keeps the saved property under the limit", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  api.apply(book, "save property Oak Cottage in Riverside at 420000");
  api.apply(book, "save property Brick House in Riverside at 610000");
  api.apply(book, "save area Riverside value 450000");
  const stored = JSON.parse(JSON.stringify(book));
  const loaded = api.loadBook(stored);
  api.apply(loaded, "find in Riverside under 500000");
  const names = api.matchingProperties(loaded).map(function (property) { return property.name; });
  assert.deepEqual(Array.from(names, String), ["Oak Cottage"]);
  assert.equal(loaded.criteria.area, "Riverside");
  assert.equal(loaded.criteria.max_value, 500000);
});

test("the recommendation names the matching property and uses the saved numbers", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  api.apply(book, "save property Oak Cottage in Riverside at 420000");
  api.apply(book, "save property Brick House in Riverside at 610000");
  api.apply(book, "save area Riverside value 450000");
  api.apply(book, "find in Riverside under 500000");
  const reply = api.apply(book, "recommend");
  const recommendation = api.recommendationFor(book);
  assert.equal(recommendation.subject, "Oak Cottage");
  assert.equal(book.recommendation.subject, "Oak Cottage");
  assert.match(recommendation.reason, /420,000/);
  assert.match(recommendation.reason, /500,000/);
  assert.match(recommendation.reason, /Riverside/);
  assert.match(recommendation.reason, /450,000/);
  assert.match(reply, /Oak Cottage/);
  assert.notEqual(recommendation.reason.trim(), "");
  assert.notEqual(recommendation.reason.toLowerCase(), "recommended");
});

test("saving the same property again keeps one identity", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  api.apply(book, "save property Oak Cottage in Riverside at 420000");
  api.apply(book, "save property Oak Cottage in Riverside at 400000");
  assert.equal(book.properties.length, 1);
  assert.equal(book.properties[0].id, "oak-cottage");
  assert.equal(book.properties[0].area, "Riverside");
  assert.equal(book.properties[0].value, 400000);
});

function homes(prices) {
  return {
    source: "Listint", complete: true,
    listings: Object.entries(prices).map(function ([id, price]) {
      return { id, title: "Home " + id, price, beds: 2, sqft: 900, kind: "Apartment", place: "Yas Island, Abu Dhabi" };
    }),
  };
}

test("each day's check keeps what is new, what changed price and the middle price", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  const watch = { area: "Yas Island", purpose: "buy" };
  api.recordCheck(book, watch, homes({ a: 100, b: 300, c: 200 }), "2026-12-15T08:00:00Z", "2026-12-15");
  api.recordCheck(book, watch, homes({ a: 90, b: 300, d: 500 }), "2026-12-16T08:00:00Z", "2026-12-16");
  // A second look on the same day adds to that day instead of replacing it.
  api.recordCheck(book, watch, homes({ a: 80, b: 300, d: 500, e: 600 }), "2026-12-16T12:00:00Z", "2026-12-16");
  const { runs, listings } = api.loadBook(JSON.parse(JSON.stringify(book))).price_checks["buy:yas island"];
  assert.equal(runs.length, 2);
  assert.equal(runs[0].median_price, 200);
  assert.equal(runs[1].median_price, 400);
  assert.equal(runs[1].new_count, 2);
  assert.equal(runs[1].change_count, 2);
  const home = listings.find(function (item) { return item.external_id === "a"; });
  assert.deepEqual(Array.from(home.prices, function (item) { return item.price; }), [100, 90, 80]);
  const gone = listings.find(function (item) { return item.external_id === "c"; });
  assert.equal(gone.last_seen, "2026-12-15T08:00:00Z");
});

test("a year of checks on twelve areas still fits in the workspace save", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  const day = Date.UTC(2026, 0, 1);
  for (let area = 0; area < 12; area++) {
    api.setWatch(book, "Area " + area, "buy", true);
    for (let i = 0; i < 100; i++) {
      const seen = new Date(day + i * 86400000).toISOString();
      const prices = {};
      for (let id = 0; id < 96; id++) prices["h" + (id + i)] = 1000000 + i * id;
      api.recordCheck(book, { area: "Area " + area, purpose: "buy" }, homes(prices), seen, seen.slice(0, 10));
    }
  }
  assert.ok(Buffer.byteLength(JSON.stringify(book)) < 60 * 1024);
  for (const check of Object.values(book.price_checks)) {
    assert.ok(check.runs.length >= 14);
    assert.ok(check.listings.length >= 1);
  }
});

test("removing an area forgets its history", function () {
  const api = loadHousing();
  const book = api.emptyBook();
  const watch = { area: "Yas Island", purpose: "rent" };
  api.setWatch(book, watch.area, watch.purpose, true);
  api.recordCheck(book, watch, homes({ a: 100 }), "2026-12-15T08:00:00Z", "2026-12-15");
  api.removeWatch(book, watch);
  assert.equal(book.daily_watches.length, 0);
  assert.equal(Object.keys(book.price_checks).length, 0);
});
