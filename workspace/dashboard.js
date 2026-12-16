"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const key = window.SovraHousing.watchKey;
  const money = new Intl.NumberFormat("en-AE", {
    style: "currency", currency: "AED", maximumFractionDigits: 0,
  });
  const date = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "Asia/Dubai" });
  const number = new Intl.NumberFormat("en-AE");
  const chart = byId("price-chart");
  const watchList = byId("watch-list");
  const watchCards = new Map();
  let selectedWatch = "";
  let savedWatches = [];
  let snapshot = null;
  let ready = false;
  let busy = false;
  let reading = false;
  let imported = false;
  let failure = "";
  let pointRuns = [];
  let liveData = "";
  let checks = {};
  let saved = new Set();
  let checking = "";
  let syncing = false;
  let shown = 0;
  const PAGE = 12;
  const standalone = window.sovra?.standalone === true;
  const DAY = 86400000;
  const HOUR = 3600000;

  function make(tag, content, className) {
    const node = document.createElement(tag);
    if (content !== undefined) node.textContent = content;
    if (className) node.className = className;
    return node;
  }

  function validCount(value) {
    return Number.isSafeInteger(value) && value >= 0;
  }

  function validRun(run) {
    return run && typeof run.seen === "string" && typeof run.day === "string" &&
      (run.status === "failed" || (["complete", "sample"].includes(run.status) &&
        validCount(run.total) && validCount(run.observed) && validCount(run.new_count) &&
        validCount(run.change_count) && (run.median_price === null || Number.isFinite(run.median_price))));
  }

  function validWatch(watch) {
    return watch && typeof watch.area === "string" && watch.area.length <= 120 &&
      ["buy", "rent"].includes(watch.purpose) && Array.isArray(watch.runs) &&
      watch.runs.length <= 90 && watch.runs.every(validRun) &&
      Array.isArray(watch.listings) && watch.listings.length <= 100;
  }

  function readSnapshot(value) {
    if (!value || value.format !== "sovra-housing/v1" || !Array.isArray(value.watches) ||
        value.watches.length > 100 || !value.watches.every(validWatch)) {
      throw new Error("This file is not a housing tracker snapshot.");
    }
    return value;
  }

  function watches() {
    const entries = new Map((snapshot?.watches || []).map((watch) => [key(watch), watch]));
    for (const watch of savedWatches) {
      const id = key(watch);
      let history = entries.get(id);
      const own = imported ? null : checks[id];
      // With both a scanner and this page's own checks, show the newer.
      if (own && !((history?.runs.at(-1)?.seen || "") > own.runs.at(-1)?.seen)) {
        history = {
          runs: own.runs, listings: own.listings, own: true,
          listing_count: own.runs.at(-1)?.observed,
        };
      }
      entries.set(id, { ...history, ...watch, saved: true });
    }
    return entries;
  }

  // "Today" for a UAE home is the UAE's day, wherever this computer is.
  function uaeDay(milliseconds = Date.now()) {
    return new Date(milliseconds + 4 * HOUR).toISOString().slice(0, 10);
  }

  function titled(watch) {
    return watch.area + " · " + (watch.purpose === "rent" ? "to rent" : "for sale");
  }

  function readFound(found) {
    if (!found || typeof found.source !== "string" || typeof found.complete !== "boolean" ||
        !Array.isArray(found.listings) || found.listings.length > 100 ||
        !found.listings.every((home) => home && typeof home.id === "string" &&
          typeof home.title === "string" && Number.isSafeInteger(home.price) && home.price > 0)) {
      throw new Error("The prices came back in a form this page cannot read.");
    }
    return found;
  }

  // Looks up one area and saves what it found. Returns a sentence when it could not.
  async function check(watch) {
    checking = watch.area;
    render();
    try {
      const found = readFound(JSON.parse(await sovra.callTool("check_prices", { area: watch.area, purpose: watch.purpose })));
      if (!found.listings.length) {
        return found.source + " lists no homes " + (watch.purpose === "rent" ? "to rent" : "for sale") +
          " in " + watch.area + " right now. Try a bigger area nearby, such as Abu Dhabi.";
      }
      imported = false;
      const kept = await window.SovraHousingWorkspace.saveCheck(watch, found, new Date().toISOString(), uaeDay());
      return kept ? "" : "The prices are on screen but not saved yet.";
    } catch (error) {
      const reason = error?.message || "The prices could not be checked.";
      return /not (?:one of|declared|available)|no tool/i.test(reason)
        ? "Update this plugin in Plugins to check prices here." : reason;
    } finally {
      checking = "";
      render();
    }
  }

  function scheduledCheck(result) {
    const { tool, arguments: inputs, output, sequence, finished_ms } = result;
    if (tool !== "check_prices" || typeof inputs?.area !== "string" ||
        !["buy", "rent"].includes(inputs.purpose) || !Number.isSafeInteger(finished_ms) ||
        !Number.isFinite(new Date(finished_ms + 4 * HOUR).getTime())) {
      return { sequence };
    }
    try {
      return {
        sequence, watch: inputs, found: readFound(output),
        seen: new Date(finished_ms).toISOString(), day: uaeDay(finished_ms),
      };
    } catch {
      return { sequence };
    }
  }

  async function syncScheduledChecks() {
    if (!ready || busy || checking || syncing || imported || typeof window.sovra?.readToolResults !== "function") {
      return !syncing;
    }
    syncing = true;
    try {
      const workspace = window.SovraHousingWorkspace;
      let after = workspace.toolResultSequence();
      // Save in batches so an interrupted import can resume without replaying it.
      for (;;) {
        const results = await sovra.readToolResults(after);
        if (!results.length) return true;
        const batch = results.map((result) => {
          if (!Number.isSafeInteger(result.sequence) || result.sequence <= after) {
            throw new Error("Sovra returned an invalid scan number.");
          }
          after = result.sequence;
          return scheduledCheck(result);
        });
        if (!await workspace.saveScheduledChecks(batch)) return false;
      }
    } catch (error) {
      say(error?.message || "Scheduled checks could not be read.");
      return false;
    } finally {
      syncing = false;
    }
  }

  // Opening the page on a new day is all it takes to keep a history going.
  async function checkDue() {
    if (standalone || typeof window.sovra?.callTool !== "function") return;
    const due = savedWatches.filter((watch) => {
      const runs = watches().get(key(watch))?.runs || [];
      return watch.active && (runs.at(-1)?.day || "") < uaeDay();
    });
    const problems = [];
    for (const watch of due) {
      const problem = await check(watch);
      if (problem) problems.push(problem);
    }
    if (problems.length) say(problems[0]);
  }

  function say(message) {
    byId("watch-status").textContent = message;
  }

  function formatDate(value) {
    const dateValue = Date.parse(value);
    return Number.isFinite(dateValue) ? date.format(dateValue) : "Unknown date";
  }

  function updateStatus(watch, runs = watch?.runs || []) {
    const status = byId("snapshot-status");
    const latest = runs.at(-1);
    const successful = runs.findLast((run) => run.status !== "failed");
    const when = successful && (successful.day === uaeDay() ? "today" : "on " + formatDate(successful.seen));
    let message = "";
    if (checking) message = "Looking up prices in " + checking + "…";
    else if (watch?.own && successful) {
      message = "Checked " + when + " on " + (watch.listings[0]?.source || "Listint") + ".";
      if (!watch.active) message += " Paused in this tracker.";
      if (successful.status === "sample") message += " There are more homes than it can read, so this is a part of them.";
    } else if (watch && !watch.active) message = "Paused. Earlier checks are kept.";
    else if (latest?.status === "failed") {
      message = "The last check did not work. " + (typeof latest.error === "string" ? latest.error : "");
      if (successful) message += " Showing prices from " + formatDate(successful.seen) + ".";
    } else if (successful) {
      message = "Checked " + when + (successful.status === "sample" ? " · part of the homes listed" : " · every home listed");
    } else if (watch) {
      message = standalone ? "Waiting for the first scan. The daily scanner must be running."
        : "Not checked yet. Choose Check again to look up prices.";
    }
    if (failure) message += " " + failure;
    if (imported) message += " Opened from a file.";
    else if (watch?.active && !watch.own && !checking && latest) {
      const now = Date.now();
      const expectedDay = new Date(now + 3 * HOUR).toISOString().slice(0, 10);
      if (latest.day < expectedDay) message += " A daily scan is missing.";
      if (snapshot && now - Date.parse(snapshot.updated_at) > 45 * 60 * 1000) {
        message += " No recent update from the scanner.";
      }
    }
    if (status.textContent !== message) status.textContent = message;
  }

  function renderWatchList(entries) {
    if (!entries.has(selectedWatch)) selectedWatch = entries.keys().next().value || "";
    for (const [id, card] of watchCards) {
      if (entries.has(id)) continue;
      card.row.remove();
      watchCards.delete(id);
    }
    for (const [id, watch] of entries) {
      let card = watchCards.get(id);
      if (!card) {
        const row = make("li");
        const button = make("button");
        button.type = "button";
        const title = make("strong");
        const price = make("span");
        const status = make("span", undefined, "muted");
        button.append(title, price, status);
        button.addEventListener("click", () => {
          selectedWatch = id;
          shown = 0;
          render();
        });
        row.append(button);
        watchList.append(row);
        card = { row, button, title, price, status };
        watchCards.set(id, card);
      }
      const latest = watch.runs?.at(-1);
      const priced = watch.runs?.findLast((run) => run.status !== "failed" && Number.isFinite(run.median_price));
      card.title.textContent = titled(watch);
      card.price.textContent = priced ? money.format(priced.median_price) + (watch.purpose === "rent" ? " / year" : "") : "No price yet";
      card.status.textContent = watch.active === false ? "Paused"
        : latest?.status === "failed" ? "Last check failed"
        : latest?.seen ? "Last checked " + formatDate(latest.seen) : "Waiting for first check";
      card.button.setAttribute("aria-label", [card.title.textContent, card.price.textContent, card.status.textContent].join(". "));
      card.button.setAttribute("aria-pressed", String(id === selectedWatch));
    }
    byId("watch-overview").hidden = entries.size === 0;
    byId("market").hidden = entries.size === 0 && !checking;
    byId("ideas").hidden = entries.size > 0;
  }

  function renderChart(runs, purpose) {
    const latestDay = Date.parse(runs.at(-1)?.day);
    const days = Number(byId("chart-range").value);
    pointRuns = runs.filter((run) => {
      const time = Date.parse(run.day);
      return time > latestDay - days * DAY && Number.isFinite(run.median_price);
    });
    const units = purpose === "rent" ? "AED for a year's rent." : "AED.";
    const range = byId("chart-range");
    range.closest("label").hidden = runs.length < 2;
    const coverage = pointRuns.some((run) => run.status === "sample")
      ? " Hollow points cover part of the homes listed by the source." : "";
    byId("chart-note").textContent = pointRuns.length === 1
      ? units + " One daily price recorded. Later checks add points here." + coverage
      : pointRuns.length > 1
        ? units + " Each point shows the median asking price for that day." + coverage
        : "There are no prices to chart in this range.";
    byId("chart-panel").hidden = runs.length === 0;
    chart.hidden = pointRuns.length === 0;
    const dates = byId("chart-dates");
    const labels = pointRuns.length ? [pointRuns[0].day] : [];
    if (pointRuns.length > 1) labels.push(pointRuns.at(-1).day);
    dates.replaceChildren(...labels.map((day) => make("span", formatDate(day))));
    draw();
  }

  function render() {
    const entries = watches();
    renderWatchList(entries);
    const watch = entries.get(selectedWatch);
    const idle = ready && !busy && !checking;
    const canCheck = !standalone && typeof window.sovra?.callTool === "function";
    byId("market-title").textContent = watch ? titled(watch) : "Asking prices";
    const canSchedule = !standalone && typeof window.sovra?.prepareDailySchedule === "function";
    byId("watch-schedule").hidden = !canSchedule;
    byId("watch-schedule").disabled = !idle;
    byId("market-schedule").hidden = !canSchedule || !watch?.saved;
    byId("market-schedule").disabled = !idle;
    const pause = byId("watch-pause");
    pause.hidden = !watch?.saved;
    pause.disabled = !idle;
    pause.textContent = watch?.active ? "Pause" : "Resume";
    byId("watch-remove").hidden = !watch?.saved;
    byId("watch-remove").disabled = !idle;
    byId("snapshot-refresh").hidden = !watch || (!canCheck && typeof window.sovra?.readSnapshot !== "function");
    byId("snapshot-refresh").disabled = !idle;
    const add = byId("watch-add");
    add.disabled = !idle;
    add.textContent = checking ? "Checking…" : canCheck ? "Check prices" : "Track daily";
    for (const idea of byId("ideas").children) idea.disabled = !idle;
    const runs = (watch?.runs || []).filter((run) => run && ["complete", "sample", "failed"].includes(run.status));
    const successful = runs.findLast((run) => run.status !== "failed");
    updateStatus(watch, runs);
    const content = byId("market-content");
    content.hidden = runs.length === 0;
    if (content.hidden) return;

    const metrics = byId("market-metrics");
    metrics.replaceChildren();
    const count = (value) => Number.isSafeInteger(value) ? number.format(value) : "—";
    const started = successful?.first || (runs.length === 1 && successful);
    for (const [label, value] of [
      [watch.purpose === "rent" ? "Typical yearly rent" : "Typical asking price",
        Number.isFinite(successful?.median_price) ? money.format(successful.median_price) : "—"],
      ["Homes found", count(successful?.observed)],
      ...(started ? [] : [
        ["New since the check before", count(successful?.new_count)],
        ["Changed price", count(successful?.change_count)],
      ]),
    ]) {
      const card = make("div");
      card.append(make("dt", label), make("dd", value));
      metrics.append(card);
    }
    renderChart(runs, watch.purpose);
    byId("scan-history").replaceChildren(...runs.slice().reverse().map((run) => {
      const coverage = run.status === "failed" ? "Did not work" : run.status === "sample" ? "Part of the homes" : "Full check";
      const details = run.status === "failed" ? (typeof run.error === "string" ? run.error : "")
        : number.format(run.observed) + (run.total > run.observed ? " of " + number.format(run.total) : "") + (run.total === 1 && run.observed === 1 ? " home" : " homes") +
          (Number.isFinite(run.median_price) ? " · typical " + money.format(run.median_price) : "") +
          (validCount(run.detail_count) && run.detail_count > 0 ? " · " + run.detail_count + " earlier listings checked" : "") +
          (typeof run.detail_error === "string" ? " · Earlier listing checks stopped. " + run.detail_error : "");
      return make("li", formatDate(run.seen) + " · " + coverage + " · " + details);
    }));
    renderListings();
  }

  function describe(home) {
    return [
      home.kind,
      home.beds === 0 ? "Studio" : home.beds > 0 ? home.beds + (home.beds === 1 ? " bedroom" : " bedrooms") : "",
      home.sqft > 0 ? number.format(home.sqft) + " sq ft" : "",
      home.place,
    ].filter((part) => typeof part === "string" && part).join(" · ");
  }

  function renderListings() {
    const watch = watches().get(selectedWatch);
    const query = byId("listing-filter").value.toLowerCase().trim();
    const latest = (watch?.runs || []).findLast((run) => run.status !== "failed")?.seen;
    const listings = (watch?.listings || []).filter((item) =>
      item && typeof item.title === "string" && typeof item.external_id === "string" &&
      Number.isSafeInteger(item.price));
    const matching = listings.filter((item) =>
      (item.title + " " + (item.place || "") + " " + item.external_id).toLowerCase().includes(query));
    const order = byId("listing-sort").value;
    if (order !== "new") matching.sort((a, b) => (order === "low" ? 1 : -1) * (a.price - b.price));
    const summary = byId("listing-summary");
    summary.textContent = !listings.length ? "No homes to show."
      : query ? number.format(matching.length) + " of " + number.format(listings.length) + " homes match"
      : watch.listing_count > listings.length
        ? "Showing " + number.format(listings.length) + " of " + number.format(watch.listing_count) + " homes" : "";
    const limit = Math.max(PAGE, shown);
    byId("listing-more").hidden = matching.length <= limit;
    byId("market-listings").replaceChildren(...matching.slice(0, limit).map((listing) => {
      const element = make("li");
      const about = make("div");
      const facts = describe(listing);
      about.append(make("strong", listing.title || "Home"));
      if (facts) about.append(make("p", facts, "muted home-details"));
      const gone = listing.last_seen !== latest && formatDate(listing.last_seen) !== formatDate(latest);
      about.append(make("p", (listing.source === "bayut" ? "Bayut" : listing.source || "Listing") +
        " " + listing.external_id + (gone ? " · No longer listed, last seen " + formatDate(listing.last_seen) : ""),
      "muted home-details"));
      const side = make("div", undefined, "price");
      side.append(make("strong", money.format(listing.price)));
      const name = listing.title + " (" + listing.external_id + ")";
      const kept = saved.has(window.SovraHousingWorkspace.homeId(name));
      const save = make("button", kept ? "Saved" : "Save", "quiet");
      save.type = "button";
      save.disabled = kept || !ready || busy || Boolean(checking);
      save.setAttribute("aria-label", (kept ? "Saved: " : "Save ") + listing.title);
      save.addEventListener("click", () => {
        window.SovraHousingWorkspace.saveHome(name, watch.area, listing.price);
      });
      const action = make("div");
      action.append(save);
      side.append(action);
      element.append(about, side);
      const prices = Array.isArray(listing.prices) ? listing.prices.filter((price) =>
        price && Number.isSafeInteger(price.price)) : [];
      if (prices.length > 1) {
        const history = make("details", undefined, "home-details");
        const values = make("ol");
        const delta = listing.price - prices.at(-2).price;
        const title = make("summary", "Price history");
        if (delta) title.append(" · ", make("span", (delta < 0 ? "Down " : "Up ") + money.format(Math.abs(delta)), delta < 0 ? "down" : "up"));
        history.append(title, values);
        for (const price of prices.slice().reverse()) {
          values.append(make("li", formatDate(price.seen) + " · " + money.format(price.price)));
        }
        element.append(history);
      }
      return element;
    }));
  }

  function draw() {
    if (chart.hidden || !pointRuns.length) return;
    const width = chart.clientWidth;
    const height = chart.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    chart.width = Math.round(width * scale);
    chart.height = Math.round(height * scale);
    const ctx = chart.getContext("2d");
    const style = getComputedStyle(chart);
    const color = (token, fallback) => style.getPropertyValue("--sovra-" + token).trim() || fallback;
    ctx.scale(scale, scale);
    ctx.font = getComputedStyle(document.documentElement).fontSize + " system-ui";
    const min = Math.min(...pointRuns.map((run) => run.median_price));
    const max = Math.max(...pointRuns.map((run) => run.median_price));
    const start = Date.parse(pointRuns[0].day);
    const end = Date.parse(pointRuns.at(-1).day);
    const left = Math.min(width * 0.43, ctx.measureText(number.format(max)).width + 14);
    const right = width - 12;
    const top = 16;
    const bottom = height - 18;
    ctx.textBaseline = "middle";
    for (const ratio of [0, 0.5, 1]) {
      const y = bottom - ratio * (bottom - top);
      ctx.fillStyle = color("muted-foreground", style.color);
      if (max !== min || ratio === 0.5) ctx.fillText(number.format(Math.round(min + ratio * (max - min))), 0, y, left - 7);
      ctx.strokeStyle = color("border", style.color);
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(right, y);
      ctx.stroke();
    }
    const points = pointRuns.map((run) => ({
      run,
      x: start === end ? (left + right) / 2 : left + (right - left) * (Date.parse(run.day) - start) / (end - start),
      y: bottom - (bottom - top) * (min === max ? 0.5 : (run.median_price - min) / (max - min)),
    }));
    const line = color("chart-one", "#245eaa");
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, line);
    gradient.addColorStop(1, "transparent");
    ctx.globalAlpha = 0.16;
    ctx.fillStyle = gradient;
    for (let index = 1; index < points.length; index++) {
      const previous = points[index - 1];
      const point = points[index];
      if (previous.run.status === "complete" && point.run.status === "complete" &&
          Date.parse(point.run.day) - Date.parse(previous.run.day) === DAY) {
        ctx.beginPath();
        ctx.moveTo(previous.x, bottom);
        ctx.lineTo(previous.x, previous.y);
        ctx.lineTo(point.x, point.y);
        ctx.lineTo(point.x, bottom);
        ctx.fill();
      }
    }
    ctx.globalAlpha = 1;
    ctx.strokeStyle = line;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    points.forEach((point, index) => {
      const previous = points[index - 1];
      if (previous && previous.run.status === "complete" && point.run.status === "complete" &&
          Date.parse(point.run.day) - Date.parse(previous.run.day) === DAY) {
        ctx.lineTo(point.x, point.y);
      } else {
        ctx.moveTo(point.x, point.y);
      }
    });
    ctx.stroke();
    for (const point of points) {
      ctx.beginPath();
      ctx.arc(point.x, point.y, 4, 0, Math.PI * 2);
      ctx.fillStyle = point.run.status === "sample" ? color("background", "Canvas") : ctx.strokeStyle;
      ctx.fill();
      ctx.stroke();
    }
  }

  async function refresh() {
    if (reading || imported || typeof window.sovra?.readSnapshot !== "function") return;
    reading = true;
    try {
      const value = await sovra.readSnapshot();
      if (value !== null) {
        const validated = readSnapshot(value);
        if (imported) return;
        const data = JSON.stringify([validated.watches, validated.preview_limited]);
        const changed = failure || liveData !== data;
        snapshot = validated;
        failure = "";
        liveData = data;
        if (changed) render();
        else updateStatus(watches().get(selectedWatch));
      } else if (snapshot || failure) {
        snapshot = null;
        failure = "";
        liveData = "";
        render();
      }
    } catch (error) {
      failure = error.message || "The scanner snapshot could not be opened.";
      render();
    } finally {
      reading = false;
    }
  }

  window.addEventListener("housing-book", (event) => {
    ({ ready, busy, checks, saved, watches: savedWatches } = event.detail);
    render();
  });
  window.addEventListener("housing-ready", async () => {
    if (await syncScheduledChecks()) await checkDue();
  }, { once: true });
  window.addEventListener("sovra-theme", draw);
  new ResizeObserver(draw).observe(chart);
  byId("listing-sort").addEventListener("change", renderListings);
  byId("listing-more").addEventListener("click", () => { shown = Math.max(PAGE, shown) + PAGE; renderListings(); });
  byId("chart-range").addEventListener("change", render);
  byId("listing-filter").addEventListener("input", renderListings);
  async function scheduleDaily(area, purpose) {
    say("");
    const message = await window.SovraHousingWorkspace.updateWatch(area, purpose, true);
    if (!message.startsWith("Daily tracking requested")) {
      say(message);
      return;
    }
    const label = purpose === "buy" ? " sale prices" : " rent prices";
    const name = Array.from(area).slice(0, 120 - label.length).join("") + label;
    try {
      await sovra.prepareDailySchedule(name, "check_prices", { area, purpose });
    } catch (error) {
      say(error.message || "Sovra could not open the schedule form.");
    }
  }

  byId("watch-schedule").addEventListener("click", () => {
    const field = byId("watch-area");
    const area = (field.value || field.placeholder).normalize("NFKC").trim().replace(/\s+/gu, " ");
    scheduleDaily(area, byId("watch-purpose").value);
  });
  byId("market-schedule").addEventListener("click", () => {
    const watch = watches().get(selectedWatch);
    if (watch?.saved) scheduleDaily(watch.area, watch.purpose);
  });
  byId("watch-add").addEventListener("click", async () => {
    const field = byId("watch-area");
    const purpose = byId("watch-purpose").value;
    // The example in the empty box is a real answer, so it works as one.
    const area = (field.value || field.placeholder).normalize("NFKC").trim().replace(/\s+/gu, " ");
    if (!standalone && typeof window.sovra?.callTool === "function") {
      const known = [...watches().values()].find((watch) => key(watch) === key({ area, purpose }));
      if (!known && savedWatches.length >= 12) {
        say("You are following 12 areas, which is the most. Remove one first.");
        return;
      }
      say("");
      const problem = await check({ area: known?.area || area, purpose });
      say(problem);
      if (problem) return;
    } else {
      const message = await window.SovraHousingWorkspace.updateWatch(area, purpose, true);
      say(message);
      if (!message.startsWith("Daily tracking requested")) return;
    }
    selectedWatch = key({ area, purpose });
    field.value = "";
    shown = 0;
    render();
  });
  byId("ideas").addEventListener("click", (event) => {
    if (!event.target.dataset.area) return;
    byId("watch-area").value = event.target.dataset.area;
    byId("watch-add").click();
  });
  byId("watch-area").addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    const request = window.SovraHousing.dailyRequest(event.target.value);
    if (request && typeof window.sovra?.prepareDailySchedule === "function") {
      scheduleDaily(request.area, request.purpose);
    } else {
      byId("watch-add").click();
    }
  });
  byId("watch-pause").addEventListener("click", async () => {
    const watch = watches().get(selectedWatch);
    if (!watch?.saved) return;
    await window.SovraHousingWorkspace.updateWatch(watch.area, watch.purpose, !watch.active);
    say("");
  });
  // Removing forgets a history that cannot be fetched again, so it asks once.
  const remove = byId("watch-remove");
  const calm = () => { remove.textContent = "Remove"; };
  remove.addEventListener("blur", calm);
  remove.addEventListener("click", async () => {
    const watch = watches().get(selectedWatch);
    if (!watch?.saved) return;
    if (remove.textContent === "Remove") {
      remove.textContent = "Remove and forget its history?";
      return;
    }
    calm();
    await window.SovraHousingWorkspace.removeWatch(watch);
  });
  byId("snapshot-import").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error("The snapshot exceeds the 5 MB preview limit.");
      snapshot = readSnapshot(JSON.parse(await file.text()));
      imported = true;
      failure = "";
    } catch (error) {
      failure = error instanceof SyntaxError ? "This file does not contain readable JSON." : error.message;
    }
    event.target.value = "";
    render();
  });
  if (!standalone) {
    const help = byId("collector-help").querySelector("code");
    help.textContent = help.textContent.replace("-m tracker ", "-m tracker --with-sovra ");
  }
  byId("snapshot-refresh").addEventListener("click", async () => {
    if (imported) {
      imported = false;
      snapshot = null;
      liveData = "";
      render();
    }
    const watch = watches().get(selectedWatch);
    await refresh();
    await syncScheduledChecks();
    if (watch && !standalone && typeof window.sovra?.callTool === "function") say(await check(watch));
  });
  if (typeof window.sovra?.readSnapshot === "function") {
    refresh();
    setInterval(refresh, 30000);
  }
  if (typeof window.sovra?.readToolResults === "function") setInterval(syncScheduledChecks, 30000);
})();
