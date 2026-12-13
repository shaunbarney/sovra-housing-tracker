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
  assert.match(recommendation.reason, /420000/);
  assert.match(recommendation.reason, /500000/);
  assert.match(recommendation.reason, /Riverside/);
  assert.match(recommendation.reason, /450000/);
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
