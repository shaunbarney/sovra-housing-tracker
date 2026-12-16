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
  const watchSelect = byId("watch-select");
  let savedWatches = [];
  let snapshot = null;
  let ready = false;
  let busy = false;
  let reading = false;
  let imported = false;
  let failure = "";
  let pointRuns = [];
  let liveData = "";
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
      entries.set(key(watch), { ...entries.get(key(watch)), ...watch, saved: true });
    }
    return entries;
  }

  function formatDate(value) {
    const dateValue = Date.parse(value);
    return Number.isFinite(dateValue) ? date.format(dateValue) : "Unknown date";
  }

  function updateStatus(watch, runs = watch?.runs || []) {
    const status = byId("snapshot-status");
    const latest = runs.at(-1);
    const successful = runs.findLast((run) => run.status !== "failed");
    let message = "Waiting for a housing scan.";
    if (watch?.active === false || watch?.active === 0) message = "Tracking paused. Earlier scans are still available.";
    else if (watch && !latest) message = "Waiting for the first scan. The daily scanner must be running.";
    if (latest?.status === "failed" && watch.active) {
      message = "Latest scan failed. " + (typeof latest.error === "string" ? latest.error : "");
      if (successful) message += " Showing the scan from " + formatDate(successful.seen) + ".";
    } else if (successful && watch.active) {
      message = "Last scanned " + formatDate(successful.seen) + " · " +
        (successful.status === "sample" ? "Sample of source results" : "Complete source scan");
    }
    if (failure) message += " " + failure;
    if (imported) {
      message += " Opened from a saved snapshot.";
    } else if (watch?.active) {
      const now = Date.now();
      const gulfTime = now + 4 * HOUR;
      const expectedDay = new Date(gulfTime - HOUR).toISOString().slice(0, 10);
      if (latest && latest.day < expectedDay) {
        message += " A scheduled daily scan is missing.";
      }
      if (snapshot && now - Date.parse(snapshot.updated_at) > 45 * 60 * 1000) {
        message += " No recent update from the scanner.";
      }
    }
    if (status.textContent !== message) status.textContent = message;
  }

  function updateSelect(entries) {
    const last = watchSelect.value;
    const options = [];
    for (const [id, watch] of entries) {
      const scope = watch.purpose === "rent" ? "annual rent" : "for sale";
      const option = make("option", watch.area + " · " + scope);
      option.value = id;
      options.push(option);
    }
    const unchanged = options.length === watchSelect.options.length &&
      options.every((option, i) => option.value === watchSelect.options[i].value &&
        option.text === watchSelect.options[i].text);
    if (!unchanged) {
      watchSelect.replaceChildren(...options);
      if (entries.has(last)) watchSelect.value = last;
    }
    watchSelect.disabled = options.length === 0;
  }

  function renderChart(runs, purpose) {
    const latestDay = Date.parse(runs.at(-1)?.day);
    const days = Number(byId("chart-range").value);
    pointRuns = runs.filter((run) => {
      const time = Date.parse(run.day);
      return time > latestDay - days * DAY && Number.isFinite(run.median_price);
    });
    byId("chart-note").textContent = pointRuns.length
      ? "AED " + (purpose === "rent" ? "per year. " : "per home. ") +
        "Hollow points show partial scans. The homes in each scan can change."
      : "A scan with asking prices is needed to draw the chart.";
    chart.hidden = pointRuns.length === 0;
    const dates = byId("chart-dates");
    const labels = pointRuns.length ? [pointRuns[0].day] : [];
    if (pointRuns.length > 1) labels.push(pointRuns.at(-1).day);
    dates.replaceChildren(...labels.map((day) => make("span", formatDate(day))));
    draw();
  }

  function render() {
    const entries = watches();
    updateSelect(entries);
    const watch = entries.get(watchSelect.value);
    const pause = byId("watch-pause");
    pause.hidden = !watch?.saved;
    pause.disabled = busy || !ready;
    pause.textContent = watch?.active ? "Pause tracking" : "Resume tracking";
    const runs = (watch?.runs || []).filter((run) => run && ["complete", "sample", "failed"].includes(run.status));
    const successful = runs.findLast((run) => run.status !== "failed");
    updateStatus(watch, runs);
    const content = byId("market-content");
    content.hidden = runs.length === 0;
    if (content.hidden) return;

    const metrics = byId("market-metrics");
    metrics.replaceChildren();
    for (const [label, value] of [
      ["Median asking price", Number.isFinite(successful?.median_price) ? money.format(successful.median_price) : "—"],
      ["Listings seen in scan", Number.isSafeInteger(successful?.observed) ? number.format(successful.observed) : "—"],
      ["First seen in scan", Number.isSafeInteger(successful?.new_count) ? number.format(successful.new_count) : "—"],
      ["Price changes in scan", Number.isSafeInteger(successful?.change_count) ? number.format(successful.change_count) : "—"],
    ]) {
      const card = make("div");
      card.append(make("dt", label), make("dd", value));
      metrics.append(card);
    }
    renderChart(runs, watch.purpose);
    byId("scan-history").replaceChildren(...runs.slice().reverse().map((run) => {
      const coverage = run.status === "failed" ? "Failed" : run.status === "sample" ? "Sample" : "Complete";
      const details = run.status === "failed" ? (typeof run.error === "string" ? run.error : "")
        : number.format(run.observed) + " seen of " + number.format(run.total) + " reported" +
          (Number.isFinite(run.median_price) ? " · median " + money.format(run.median_price) : "") +
          (validCount(run.detail_count) && run.detail_count > 0 ? " · " + run.detail_count + " earlier listings checked" : "") +
          (typeof run.detail_error === "string" ? " · Earlier listing checks stopped. " + run.detail_error : "");
      return make("li", formatDate(run.seen) + " · " + coverage + " · " + details);
    }));
    renderListings();
  }

  function renderListings() {
    const watch = watches().get(watchSelect.value);
    const query = byId("listing-filter").value.toLowerCase().trim();
    const list = byId("market-listings");
    const listings = (watch?.listings || []).filter((item) =>
      item && typeof item.title === "string" && typeof item.external_id === "string" &&
      Number.isSafeInteger(item.price));
    const matching = listings.filter((item) =>
      (item.title + " " + item.external_id).toLowerCase().includes(query));
    const summary = byId("listing-summary");
    summary.textContent = Number.isSafeInteger(watch?.listing_count)
      ? number.format(matching.length) + " shown · " + number.format(watch.listing_count) + " distinct listings tracked"
      : "No recent listings to show.";
    if (snapshot?.preview_limited) summary.textContent += " · Compact preview";
    list.replaceChildren(...matching.map((listing) => {
      const element = make("li");
      const header = make("div", undefined, "listing-heading");
      header.append(make("strong", listing.title), make("strong", money.format(listing.price)));
      element.append(header, make("p", (listing.source === "bayut" ? "Bayut" : (listing.source || "Listing")) + " " + listing.external_id + " · Last seen " +
        formatDate(listing.last_seen), "muted"));
      const prices = Array.isArray(listing.prices) ? listing.prices.filter((price) =>
        price && Number.isSafeInteger(price.price)) : [];
      if (prices.length > 1) {
        const history = make("details");
        const values = make("ol");
        const previous = prices.at(-2).price;
        const delta = listing.price - previous;
        const change = delta === 0 ? "" : " · " + (delta < 0 ? "Down " : "Up ") + money.format(Math.abs(delta));
        history.append(make("summary", "Price history" + change), values);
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
        else updateStatus(watches().get(watchSelect.value));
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
    ({ ready, busy, watches: savedWatches } = event.detail);
    render();
  });
  window.addEventListener("sovra-theme", draw);
  new ResizeObserver(draw).observe(chart);
  watchSelect.addEventListener("change", render);
  byId("chart-range").addEventListener("change", render);
  byId("listing-filter").addEventListener("input", renderListings);
  byId("watch-add").addEventListener("click", async () => {
    const area = byId("watch-area").value;
    const purpose = byId("watch-purpose").value;
    const message = await window.SovraHousingWorkspace.updateWatch(area, purpose, true);
    byId("watch-status").textContent = message;
    if (message.startsWith("Daily tracking requested")) {
      const cleaned = area.normalize("NFKC").trim().replace(/\s+/gu, " ");
      watchSelect.value = key({ area: cleaned, purpose });
      byId("watch-area").value = "";
      render();
    }
  });
  byId("watch-area").addEventListener("keydown", (event) => {
    if (event.key === "Enter") byId("watch-add").click();
  });
  byId("watch-pause").addEventListener("click", async () => {
    const watch = watches().get(watchSelect.value);
    if (!watch?.saved) return;
    byId("watch-status").textContent = await window.SovraHousingWorkspace.updateWatch(watch.area, watch.purpose, !watch.active);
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
  if (!window.sovra?.standalone) {
    const help = byId("collector-help").querySelector("code");
    help.textContent = help.textContent.replace("-m tracker ", "-m tracker --with-sovra ");
  }
  if (typeof window.sovra?.readSnapshot === "function") {
    byId("snapshot-refresh").hidden = false;
    byId("snapshot-refresh").addEventListener("click", () => {
      if (imported) {
        imported = false;
        snapshot = null;
        liveData = "";
        render();
      }
      refresh();
    });
    refresh();
    setInterval(refresh, 30000);
  }
})();
