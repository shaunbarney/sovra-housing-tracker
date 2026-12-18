"use strict";
(function () {
  function asciiLower(text) {
    return text.replace(/[A-Z]/g, function (letter) {
      return String.fromCharCode(letter.charCodeAt(0) + 32);
    });
  }

  function emptyBook() {
    return {
      properties: [],
      area_values: [],
      criteria: { area: null, max_value: null },
      recommendation: null,
      daily_watches: [],
      price_checks: {},
      tool_result_sequence: 0,
    };
  }

  const money = new Intl.NumberFormat("en-AE", {
    style: "currency", currency: "AED", maximumFractionDigits: 0,
  });

  // The whole workspace save may hold 64 KB. Leave room for homes and notes.
  const CHECK_BYTES = 48 * 1024;
  const MAX_RUNS = 90;
  const MAX_KNOWN = 400;

  function bytes(value) {
    return encodeURIComponent(JSON.stringify(value)).replace(/%../g, "x").length;
  }

  function median(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort(function (a, b) { return a - b; });
    const middle = sorted.length >> 1;
    return sorted.length % 2 ? sorted[middle] : Math.round((sorted[middle - 1] + sorted[middle]) / 2);
  }

  function object(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  }

  function loadChecks(value) {
    const checks = {};
    Object.entries(object(value) || {}).slice(0, 12).forEach(function (entry) {
      const saved = object(entry[1]);
      if (!saved || !Array.isArray(saved.runs) || !Array.isArray(saved.listings)) return;
      const known = {};
      Object.entries(object(saved.known) || {}).slice(-MAX_KNOWN).forEach(function (price) {
        if (positiveInteger(price[1]) !== null) known[price[0]] = price[1];
      });
      checks[entry[0]] = {
        runs: saved.runs.filter(object).slice(-MAX_RUNS),
        listings: saved.listings.filter(object),
        known: known,
      };
    });
    return checks;
  }

  // Adds one look at the market to an area's history. Checking twice in a day
  // updates that day, so a chart point is always one day.
  function recordCheck(book, watch, found, seen, day) {
    const key = watchKey(watch);
    const before = book.price_checks[key] || { runs: [], listings: [], known: {} };
    const earlier = new Map(before.listings.map(function (item) { return [item.external_id, item]; }));
    const known = Object.assign({}, before.known);
    const first = before.runs.length === 0;
    let added = 0;
    let changed = 0;
    const listings = found.listings.map(function (home) {
      const previous = known[home.id];
      const saved = earlier.get(home.id);
      const prices = saved ? saved.prices.slice() : [];
      if (previous === undefined) added++;
      else if (previous !== home.price) changed++;
      if (!prices.length && previous !== undefined && previous !== home.price) {
        prices.push({ seen: before.runs.at(-1).seen, price: previous });
      }
      if (!prices.length || prices.at(-1).price !== home.price) prices.push({ seen: seen, price: home.price });
      // Delete first: the newest homes stay last, and the oldest are dropped.
      delete known[home.id];
      known[home.id] = home.price;
      earlier.delete(home.id);
      return {
        source: found.source, external_id: home.id, title: home.title, price: home.price,
        beds: home.beds, sqft: home.sqft, kind: home.kind, place: home.place,
        first_seen: saved ? saved.first_seen : seen, last_seen: seen, prices: prices.slice(-8),
      };
    });
    const sameDay = before.runs.length && before.runs.at(-1).day === day ? before.runs.at(-1) : null;
    const run = {
      day: day, seen: seen, status: found.complete ? "complete" : "sample",
      total: listings.length, observed: listings.length,
      median_price: median(listings.map(function (home) { return home.price; })),
      new_count: added + (sameDay ? sameDay.new_count : 0),
      change_count: changed + (sameDay ? sameDay.change_count : 0),
      first: first || Boolean(sameDay && sameDay.first),
    };
    book.price_checks[key] = {
      runs: before.runs.slice(0, sameDay ? -1 : undefined).concat(run).slice(-MAX_RUNS),
      listings: listings.concat(Array.from(earlier.values())),
      known: Object.fromEntries(Object.entries(known).slice(-MAX_KNOWN)),
    };
    trimChecks(book);
  }

  // Shares the space fairly: history and prices outlive listing details.
  function trimChecks(book) {
    for (const limit of [96, 60, 40, 25, 15, 8, 4, 1]) {
      Object.values(book.price_checks).forEach(function (check) {
        check.listings = check.listings.slice(0, limit);
      });
      if (bytes(book.price_checks) <= CHECK_BYTES) return;
    }
    for (const limit of [200, 100, 40]) {
      Object.values(book.price_checks).forEach(function (check) {
        check.known = Object.fromEntries(Object.entries(check.known).slice(-limit));
        check.runs = check.runs.slice(-Math.max(14, limit / 4));
      });
      if (bytes(book.price_checks) <= CHECK_BYTES) return;
    }
  }

  function recordScheduledChecks(book, results) {
    for (const result of results) {
      if (result.sequence <= book.tool_result_sequence) continue;
      book.tool_result_sequence = result.sequence;
      if (!result.watch || !result.found) continue;
      const watch = book.daily_watches.find(function (saved) {
        return saved.active && watchKey(saved) === watchKey(result.watch);
      });
      if (!watch) continue;
      const last = book.price_checks[watchKey(watch)]?.runs.at(-1);
      if (!last || last.seen < result.seen) {
        recordCheck(book, watch, result.found, result.seen, result.day);
      }
    }
  }

  function removeWatch(book, watch) {
    const key = watchKey(watch);
    book.daily_watches = book.daily_watches.filter(function (saved) { return watchKey(saved) !== key; });
    delete book.price_checks[key];
    return "Removed " + watch.area + ".";
  }

  function removeProperty(book, id) {
    book.properties = book.properties.filter(function (saved) { return saved.id !== id; });
    book.recommendation = null;
    return "Removed.";
  }

  function slug(name) {
    return name.trim().split(/\s+/).map(asciiLower).join("-");
  }

  function parseValue(text) {
    const digits = String(text).replace(/[^0-9]/g, "");
    if (!digits) return null;
    const value = Number(digits);
    if (!Number.isSafeInteger(value) || value <= 0) return null;
    return value;
  }

  function stripPrefix(text, prefix) {
    if (asciiLower(text).startsWith(asciiLower(prefix))) {
      return text.slice(prefix.length).trim();
    }
    return null;
  }

  function splitCi(text, needle) {
    const at = asciiLower(text).indexOf(asciiLower(needle));
    if (at < 0) return null;
    return [text.slice(0, at).trim(), text.slice(at + needle.length).trim()];
  }

  function upsert(list, item) {
    const index = list.findIndex(function (saved) { return saved.id === item.id; });
    if (index >= 0) list[index] = item;
    else list.push(item);
  }

  function positiveInteger(value) {
    const number = Number(value);
    return Number.isInteger(number) && number > 0 ? number : null;
  }

  function loadBook(value) {
    const book = emptyBook();
    if (!value || typeof value !== "object" || Array.isArray(value)) return book;
    const properties = Array.isArray(value.properties) ? value.properties : [];
    properties.forEach(function (item) {
      if (!item || typeof item.name !== "string" || typeof item.area !== "string") return;
      const name = item.name.trim();
      const area = item.area.trim();
      const amount = positiveInteger(item.value);
      if (!name || !area || amount === null) return;
      upsert(book.properties, { id: slug(name), name: name, area: area, value: amount });
    });
    const areas = Array.isArray(value.area_values) ? value.area_values : [];
    areas.forEach(function (item) {
      if (!item || typeof item.area !== "string") return;
      const area = item.area.trim();
      const amount = positiveInteger(item.value);
      if (!area || amount === null) return;
      upsert(book.area_values, { id: slug(area), area: area, value: amount });
    });
    const criteria = value.criteria;
    if (criteria && typeof criteria === "object" && !Array.isArray(criteria)) {
      if (typeof criteria.area === "string" && criteria.area.trim()) {
        book.criteria.area = criteria.area.trim();
      }
      const max = positiveInteger(criteria.max_value);
      if (max !== null) book.criteria.max_value = max;
    }
    const recommendation = value.recommendation;
    if (
      recommendation &&
      typeof recommendation.subject === "string" &&
      typeof recommendation.reason === "string"
    ) {
      const subject = recommendation.subject.trim();
      const reason = recommendation.reason.trim();
      if (subject && reason) book.recommendation = { subject: subject, reason: reason };
    }
    book.price_checks = loadChecks(value.price_checks);
    if (Number.isSafeInteger(value.tool_result_sequence) && value.tool_result_sequence >= 0) {
      book.tool_result_sequence = value.tool_result_sequence;
    }
    if (Array.isArray(value.daily_watches)) {
      value.daily_watches.slice(0, 12).forEach(function (watch) {
        if (watch && typeof watch.area === "string" && typeof watch.active === "boolean" &&
            ["buy", "rent"].includes(watch.purpose) && cleanArea(watch.area)) {
          const area = cleanArea(watch.area);
          if (!book.daily_watches.some(function (saved) {
            return watchKey(saved) === watchKey({ area, purpose: watch.purpose });
          })) book.daily_watches.push({ area, purpose: watch.purpose, active: watch.active });
        }
      });
    }
    return book;
  }

  function cleanArea(value) {
    const name = value.normalize("NFKC").trim().replace(/\s+/gu, " ");
    return name.length <= 120 && /[\p{L}\p{N}]/u.test(name) && !/\p{C}/u.test(name) ? name : "";
  }

  function watchKey(watch) {
    return watch.purpose + ":" + watch.area.toLowerCase();
  }

  function setWatch(book, area, purpose, active) {
    area = cleanArea(area);
    if (!area || !["buy", "rent"].includes(purpose)) return "Enter an area, such as Abu Dhabi.";
    const key = watchKey({ area, purpose });
    const existing = book.daily_watches.find(function (watch) { return watchKey(watch) === key; });
    if (existing) existing.active = active;
    else if (!active) return "That area is not being tracked.";
    else if (book.daily_watches.length >= 12) return "The daily tracker supports up to 12 area and listing-type pairs.";
    else book.daily_watches.push({ area, purpose, active });
    return active ? "Daily tracking requested for " + area + "." : "Tracking paused for " + area + ".";
  }

  function findArea(book, area) {
    return book.area_values.find(function (saved) {
      return asciiLower(saved.area) === asciiLower(area);
    }) || null;
  }

  function matchingProperties(book) {
    return book.properties.filter(function (property) {
      const areaOk = book.criteria.area == null ||
        asciiLower(property.area) === asciiLower(book.criteria.area);
      const valueOk = book.criteria.max_value == null || property.value <= book.criteria.max_value;
      return areaOk && valueOk;
    });
  }

  function propertyReason(book, property) {
    let reason;
    if (book.criteria.max_value != null) {
      reason = property.name + " in " + property.area + " is listed at " + money.format(property.value) +
        ", which is under your limit of " + money.format(book.criteria.max_value) + ".";
    } else {
      reason = property.name + " in " + property.area + " is the lowest price you saved, at " +
        money.format(property.value) + ".";
    }
    const area = findArea(book, property.area);
    if (area) {
      reason += " The saved area value for " + area.area + " is " + money.format(area.value) + ".";
    }
    return reason;
  }

  function areaRecommendation(area) {
    return {
      subject: area.area,
      reason: "No saved property fits. The saved area value for " + area.area + " is " + money.format(area.value) + ".",
    };
  }

  function recommendationFor(book) {
    const matches = matchingProperties(book);
    if (matches.length) {
      let best = matches[0];
      matches.forEach(function (property) {
        if (property.value < best.value) best = property;
      });
      return { subject: best.name, reason: propertyReason(book, best) };
    }
    if (book.criteria.area) {
      const area = findArea(book, book.criteria.area);
      if (area) return areaRecommendation(area);
    }
    if (book.area_values.length) return areaRecommendation(book.area_values[0]);
    return null;
  }

  function saveProperty(book, rest) {
    const named = splitCi(rest, " in ");
    if (!named) {
      return "Say save property, the name, in the area, at the value. For example: save property Oak Cottage in Riverside at 420000.";
    }
    const priced = splitCi(named[1], " at ");
    if (!priced) {
      return "Add the value after at. For example: save property Oak Cottage in Riverside at 420000.";
    }
    const value = parseValue(priced[1]);
    if (value === null) return "The value needs to be a number, like 420000.";
    const name = named[0].trim();
    const area = priced[0].trim();
    if (!name || !area) return "A property needs a name and an area.";
    const property = { id: slug(name), name: name, area: area, value: value };
    upsert(book.properties, property);
    book.recommendation = null;
    return "Saved property " + property.name + " in " + property.area + " at " + money.format(property.value) + ".";
  }

  function saveArea(book, rest) {
    const priced = splitCi(rest, " value ") || splitCi(rest, " at ");
    if (!priced) {
      return "Say save area, the area, value, and the number. For example: save area Riverside value 450000.";
    }
    const value = parseValue(priced[1]);
    if (value === null) return "The area value needs to be a number, like 450000.";
    const area = priced[0].trim();
    if (!area) return "An area value needs the area's name.";
    const saved = { id: slug(area), area: area, value: value };
    upsert(book.area_values, saved);
    book.recommendation = null;
    return "Saved area " + saved.area + " at " + money.format(saved.value) + ".";
  }

  function find(book, text) {
    const inArea = splitCi(text, " in ");
    if (inArea) {
      const limited = splitCi(inArea[1], " under ");
      if (limited) {
        book.criteria.area = limited[0].trim();
        book.criteria.max_value = parseValue(limited[1]);
      } else {
        book.criteria.area = inArea[1].trim();
        book.criteria.max_value = null;
      }
    } else {
      const limited = splitCi(text, " under ");
      if (limited) book.criteria.max_value = parseValue(limited[1]);
    }
    book.recommendation = null;
    const names = matchingProperties(book).map(function (property) { return property.name; });
    if (!names.length) return "No saved property matches.";
    return "Matching properties: " + names.join(", ") + ".";
  }

  function recommend(book) {
    const recommendation = recommendationFor(book);
    if (!recommendation) {
      book.recommendation = null;
      return "Save a property or an area value first, then ask for a recommendation.";
    }
    book.recommendation = recommendation;
    return "Recommendation: " + recommendation.subject + ". " + recommendation.reason;
  }

  function dailyRequest(text) {
    const match = String(text).trim().match(/^track\s+(?:the\s+)?(?:area\s+)?(.+)$/iu);
    if (!match) return null;
    const details = match[1].replace(/[.!?]+$/, "").replace(/\s+(?:every day|daily)$/i, "");
    if (/^(?:property|home)\s+/iu.test(details) || /\s(?:value|at)\s+[\d,]+$/iu.test(details)) return null;
    const purpose = /\s+for rent$/i.test(details) ? "rent" : "buy";
    const area = cleanArea(details.replace(/\s+for (?:rent|sale)$/i, "")
      .replace(/\s+(?:every day|daily)$/i, ""));
    return area ? { area, purpose } : null;
  }

  function apply(book, text) {
    const trimmed = String(text).trim();
    const property = stripPrefix(trimmed, "save property");
    if (property !== null) return saveProperty(book, property);
    const tracked = stripPrefix(trimmed, "track property");
    if (tracked !== null) return saveProperty(book, tracked);
    const area = stripPrefix(trimmed, "save area");
    if (area !== null) return saveArea(book, area);
    const trackedArea = stripPrefix(trimmed, "track area");
    if (trackedArea !== null && / (value|at) /i.test(trackedArea)) return saveArea(book, trackedArea);
    const daily = dailyRequest(trimmed);
    if (daily) return setWatch(book, daily.area, daily.purpose, true);
    const lower = asciiLower(trimmed);
    if (
      lower.startsWith("find") ||
      lower.startsWith("what matches") ||
      lower.startsWith("show matching") ||
      lower.startsWith("list")
    ) {
      return find(book, trimmed);
    }
    if (lower.indexOf("recommend") >= 0 || lower.startsWith("what should")) return recommend(book);
    return "Try: save property Oak Cottage in Riverside at 420000. You can also type find in Riverside under 500000, or recommend.";
  }

  const api = {
    emptyBook: emptyBook,
    loadBook: loadBook,
    apply: apply,
    matchingProperties: matchingProperties,
    recommendationFor: recommendationFor,
    watchKey: watchKey,
    setWatch: setWatch,
    dailyRequest: dailyRequest,
    recordCheck: recordCheck,
    recordScheduledChecks: recordScheduledChecks,
    removeWatch: removeWatch,
    money: money,
  };
  window.SovraHousing = api;

  if (typeof document === "undefined") return;

  const byId = function (id) { return document.getElementById(id); };
  let book = emptyBook();
  let revision = 0;
  let ready = false;
  let busy = false;
  let pending = [];
  let draftActions = [];
  let notice = "";
  let saveFailed = false;

  function setStatus(text) { byId("status").textContent = text; }

  function render() {
    const properties = byId("properties");
    const areas = byId("areas");
    properties.replaceChildren();
    areas.replaceChildren();
    book.properties.forEach(function (property) {
      const item = document.createElement("li");
      item.id = "housing-property-" + property.id;
      const words = document.createElement("span");
      const name = document.createElement("strong");
      name.textContent = property.name;
      words.append(name, " in " + property.area + " · " + money.format(property.value));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "quiet";
      remove.textContent = "Remove";
      remove.disabled = busy || !ready;
      remove.setAttribute("aria-label", "Remove " + property.name);
      remove.addEventListener("click", function () {
        change(function (current) { return removeProperty(current, property.id); });
      });
      item.append(words, remove);
      properties.append(item);
    });
    if (!book.properties.length) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "Nothing saved yet. Choose Save beside a home above to keep it here.";
      properties.append(empty);
    }
    book.area_values.forEach(function (area) {
      const item = document.createElement("li");
      item.id = "housing-area-" + area.id;
      item.textContent = area.area + " · " + money.format(area.value);
      areas.append(item);
    });
    byId("area-values").hidden = !book.area_values.length;
    const matches = matchingProperties(book).map(function (property) { return property.name; });
    const filtered = book.criteria.area != null || book.criteria.max_value != null;
    byId("matches").hidden = !filtered;
    byId("matches").textContent = matches.length
      ? "Matching homes: " + matches.join(", ") + "."
      : "No saved home matches.";
    byId("housing-recommendation").hidden = !book.recommendation;
    byId("recommendation-text").textContent = book.recommendation
      ? book.recommendation.subject + ". " + book.recommendation.reason : "";
    byId("notice").textContent = notice;
    byId("housing-chat-send").disabled = busy;
    byId("housing-retry").hidden = !saveFailed;
    byId("housing-retry").disabled = busy;
    byId("watch-add").disabled = !ready || busy;
    window.dispatchEvent(new CustomEvent("housing-book", {
      detail: {
        watches: book.daily_watches, checks: book.price_checks, ready, busy, saveFailed,
        saved: new Set(book.properties.map(function (property) { return property.id; })),
      },
    }));
    reportUnsaved();
  }

  // Every change here is saved at once, so leaving only risks a failed save or a
  // home that is typed but not added yet.
  function reportUnsaved() {
    if (typeof sovra.setUnsaved !== "function") return;
    sovra.setUnsaved(saveFailed || busy || byId("housing-chat-input").value.trim() !== "");
  }

  function applyDraft(action) {
    draftActions.push(action);
    notice = action(book);
  }

  function change(action) {
    if (!ready || busy) return Promise.resolve();
    applyDraft(action);
    render();
    return save();
  }

  async function save(rebase = false) {
    if (!ready || busy) return;
    busy = true;
    setStatus("Saving…");
    render();
    try {
      if (rebase) {
        const latest = await sovra.readState();
        book = loadBook(latest.value);
        revision = latest.revision;
        draftActions.forEach(function (action) { notice = action(book); });
      }
      const saved = await sovra.saveState(book, revision);
      revision = saved.revision;
      book = loadBook(saved.value);
      setStatus("Saved");
      byId("error").textContent = "";
      saveFailed = false;
      draftActions = [];
    } catch (error) {
      byId("error").textContent = error && error.message ? error.message : "The homes could not be saved.";
      saveFailed = true;
      setStatus("Your changes are still on screen.");
    } finally {
      busy = false;
      render();
    }
  }

  function submitLine(text) {
    const trimmed = String(text).trim();
    if (!trimmed || busy) return;
    byId("housing-chat-input").value = "";
    if (!ready) {
      notice = apply(book, trimmed);
      pending.push(trimmed);
      render();
      return;
    }
    applyDraft(function (current) { return apply(current, trimmed); });
    render();
    save();
  }

  window.SovraHousingWorkspace = {
    toolResultSequence: function () { return book.tool_result_sequence; },
    saveScheduledChecks: async function (results) {
      if (!ready || busy || saveFailed) return false;
      await change(function (current) {
        recordScheduledChecks(current, results);
        return "";
      });
      return !saveFailed;
    },
    updateWatch: async function (area, purpose, active) {
      if (!ready || busy) return "";
      applyDraft(function (current) { return setWatch(current, area, purpose, active); });
      await save();
      return saveFailed ? "The watch is still on screen. Retry saving to apply it." : notice;
    },
    saveCheck: async function (watch, found, seen, day) {
      await change(function (current) {
        // Checking a paused area by hand does not switch its daily checks back on.
        const followed = current.daily_watches.some(function (saved) { return watchKey(saved) === watchKey(watch); });
        if (!followed) setWatch(current, watch.area, watch.purpose, true);
        recordCheck(current, watch, found, seen, day);
        return "";
      });
      return !saveFailed;
    },
    removeWatch: function (watch) {
      return change(function (current) { return removeWatch(current, watch); });
    },
    saveHome: function (name, area, value) {
      return change(function (current) {
        upsert(current.properties, { id: slug(name), name: name, area: area, value: value });
        current.recommendation = null;
        return "Saved " + name + ".";
      });
    },
    homeId: slug,
  };
  byId("housing-retry").addEventListener("click", function () { save(true); });

  byId("housing-chat-send").addEventListener("click", function () {
    submitLine(byId("housing-chat-input").value);
  });
  byId("housing-chat-input").addEventListener("input", reportUnsaved);
  byId("housing-chat-input").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      submitLine(byId("housing-chat-input").value);
    }
  });

  // Both scripts are deferred, so this waits for dashboard.js. Data that arrives
  // first, as it can on a phone, would be announced to nobody and never drawn.
  document.addEventListener("DOMContentLoaded", async function () {
    try {
      const saved = await sovra.readState();
      revision = saved.revision;
      book = loadBook(saved.value);
      ready = true;
      const lines = pending.splice(0, pending.length);
      lines.forEach(function (line) {
        applyDraft(function (current) { return apply(current, line); });
      });
      if (lines.length) {
        await save();
      } else {
        setStatus("");
        render();
      }
      window.dispatchEvent(new CustomEvent("housing-ready"));
    } catch (error) {
      byId("error").textContent = error && error.message ? error.message : "The saved homes could not be read.";
      setStatus("Your saved homes are safe. Choose Reopen at the top to try again.");
    }
  });
})();
