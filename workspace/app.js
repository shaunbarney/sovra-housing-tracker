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
    };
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
      reason = property.name + " in " + property.area + " is listed at " + property.value +
        ", which is under your limit of " + book.criteria.max_value + ".";
    } else {
      reason = property.name + " in " + property.area + " is the lowest saved value at " +
        property.value + ".";
    }
    const area = findArea(book, property.area);
    if (area) {
      reason += " The saved area value for " + area.area + " is " + area.value + ".";
    }
    return reason;
  }

  function areaRecommendation(area) {
    return {
      subject: area.area,
      reason: "No saved property fits. The saved area value for " + area.area + " is " + area.value + ".",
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
    return "Saved property " + property.name + " in " + property.area + " at " + property.value + ".";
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
    return "Saved area " + saved.area + " at " + saved.value + ".";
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
    const daily = trimmed.match(/^track\s+(?:the\s+)?(?:area\s+)?(.+)$/iu);
    if (daily) {
      const details = daily[1].replace(/[.!?]+$/, "").replace(/\s+(?:every day|daily)$/i, "");
      const purpose = /\s+for rent$/i.test(details) ? "rent" : "buy";
      const areaName = details.replace(/\s+for (?:rent|sale)$/i, "")
        .replace(/\s+(?:every day|daily)$/i, "");
      return setWatch(book, areaName, purpose, true);
    }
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
    return "Tell me to save a property, save an area value, find matches, or recommend.";
  }

  const api = {
    emptyBook: emptyBook,
    loadBook: loadBook,
    apply: apply,
    matchingProperties: matchingProperties,
    recommendationFor: recommendationFor,
    watchKey: watchKey,
    setWatch: setWatch,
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
      item.textContent = "property " + property.name + " in " + property.area + " value " + property.value;
      properties.append(item);
    });
    if (!book.properties.length) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "No property saved yet.";
      properties.append(empty);
    }
    book.area_values.forEach(function (area) {
      const item = document.createElement("li");
      item.id = "housing-area-" + area.id;
      item.textContent = "area " + area.area + " value " + area.value;
      areas.append(item);
    });
    if (!book.area_values.length) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = "No area value saved yet.";
      areas.append(empty);
    }
    const matches = matchingProperties(book).map(function (property) { return property.name; });
    byId("matches").textContent = matches.length
      ? "Matching properties: " + matches.join(", ") + "."
      : "No saved property matches yet.";
    byId("recommendation-text").textContent = book.recommendation
      ? "Recommendation: " + book.recommendation.subject + ". " + book.recommendation.reason
      : "No recommendation yet.";
    byId("notice").textContent = notice;
    byId("housing-chat-send").disabled = busy;
    byId("housing-retry").hidden = !saveFailed;
    byId("housing-retry").disabled = busy;
    byId("watch-add").disabled = !ready || busy;
    window.dispatchEvent(new CustomEvent("housing-book", {
      detail: { watches: book.daily_watches, ready, busy, saveFailed },
    }));
  }

  function applyDraft(action) {
    draftActions.push(action);
    notice = action(book);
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
      setStatus("Saved on this computer.");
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
    updateWatch: async function (area, purpose, active) {
      if (!ready || busy) return "";
      applyDraft(function (current) { return setWatch(current, area, purpose, active); });
      await save();
      return saveFailed ? "The watch is still on screen. Retry saving to apply it." : notice;
    },
  };
  byId("housing-retry").addEventListener("click", function () { save(true); });

  byId("housing-chat-send").addEventListener("click", function () {
    submitLine(byId("housing-chat-input").value);
  });
  byId("housing-chat-input").addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      submitLine(byId("housing-chat-input").value);
    }
  });

  (async function () {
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
        setStatus("Ready.");
        render();
      }
    } catch (error) {
      byId("error").textContent = error && error.message ? error.message : "The saved homes could not be read.";
      setStatus("Your saved homes have not been changed. Choose Reopen to try again.");
    }
  })();
})();
