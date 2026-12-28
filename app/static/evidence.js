const datasetForm = byId("upload-source");
const priceForm = byId("price-form");
let priceSource;
let report;
let previousQuestion;
window.openPrice = entry => {
  priceSource = entry.source;
  priceForm.reset();
  priceForm.elements.plan.value = entry.plan || "";
  priceForm.elements.price.value = entry.cents == null ? "" : entry.cents / 100;
  priceForm.elements.url.value = entry.url;
  byId("price-company").textContent = entry.name;
  message("price-status");
  byId("price-dialog").showModal();
};
priceForm.onsubmit = async event => {
  event.preventDefault();
  const fields = priceForm.elements;
  const button = priceForm.querySelector("button");
  button.disabled = true;
  try {
    await request("/api/competitors/price", {source: priceSource, plan: fields.plan.value,
      monthly_cents: Math.round(Number(fields.price.value) * 100), url: fields.url.value});
    byId("price-dialog").close();
    await loadBenchmarks();
    message("radar-status", "User-reported price saved.");
  } catch (error) { message("price-status", error.message); }
  finally { button.disabled = false; }
};
function addText(node, tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  node.append(element);
  return element;
}

function showTools(id, trace = []) {
  const list = byId(id);
  list.replaceChildren();
  for (const item of trace) {
    addText(list, "li", [item.tool, item.detail, item.status].join(" · "));
  }
  const limited = trace.filter(item => item.status === "HTTP 429");
  if (limited.length) {
    const last = trace.slice(trace.indexOf(limited.at(-1)) + 1)
      .find(item => item.tool === "gemini" && item.status === "completed");
    byId("provider-limit").textContent = "Rate limit reached on " + limited.map(item => item.detail).join(", ") +
      (last ? ". Rotated to " + last.detail + "." : ". Local fallback router was used.");
    byId("provider-limit").hidden = false;
  } else if (trace.some(item => item.tool === "gemini")) {
    byId("provider-limit").hidden = true;
  }
}

function plot(container, chart) {
  container.hidden = false;
  container.replaceChildren();
  addText(container, "h3", chart.label);
  const format = chart.unit === "usd_cents" ? money :
    chart.unit === "percent" ? value => value + "%" : value => String(value);
  const points = chart.points || [];

  if (chart.kind === "forecast_band" && chart.observed && chart.forecast) {
    const canvas = document.createElement("canvas");
    canvas.width = 760;
    canvas.height = 250;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", chart.label + ". Exact values below.");
    container.append(canvas);
    const ctx = canvas.getContext("2d");
    const padL = 62, padR = 24, padT = 22, padB = 30;
    const obs = chart.observed;
    const fc = chart.forecast;
    const total = obs.length + fc.length;
    const allVals = [...obs.map(p => p.value), ...fc.flatMap(p => [p.p10, p.p90])];
    const minV = Math.max(0, Math.min(...allVals) * 0.9);
    const maxV = Math.max(minV + 1, Math.max(...allVals) * 1.08);
    const x = i => padL + i * (canvas.width - padL - padR) / Math.max(1, total - 1);
    const y = v => canvas.height - padB - (v - minV) / (maxV - minV) * (canvas.height - padT - padB);
    ctx.strokeStyle = "#e5dfd5";
    ctx.fillStyle = "#68655e";
    ctx.font = "11px system-ui, sans-serif";
    for (let r = 0; r <= 4; r++) {
      const val = minV + (maxV - minV) * r / 4;
      const py = y(val);
      ctx.beginPath(); ctx.moveTo(padL, py); ctx.lineTo(canvas.width - padR, py); ctx.stroke();
      ctx.fillText(money(Math.round(val)), 4, py + 4);
    }
    // P10-P90 shaded uncertainty band.
    const lastObs = obs.at(-1);
    const bandStart = obs.length - 1;
    ctx.fillStyle = "rgba(191, 152, 54, 0.22)";
    ctx.beginPath();
    ctx.moveTo(x(bandStart), y(lastObs.value));
    fc.forEach((p, i) => ctx.lineTo(x(obs.length + i), y(p.p90)));
    for (let i = fc.length - 1; i >= 0; i--) ctx.lineTo(x(obs.length + i), y(fc[i].p10));
    ctx.closePath(); ctx.fill();
    // Solid observed line.
    ctx.strokeStyle = "#1a3a5c"; ctx.lineWidth = 3; ctx.setLineDash([]);
    ctx.beginPath();
    obs.forEach((p, i) => i ? ctx.lineTo(x(i), y(p.value)) : ctx.moveTo(x(i), y(p.value)));
    ctx.stroke();
    // Dashed P50 forecast line.
    ctx.strokeStyle = "#a17a21"; ctx.lineWidth = 2.5; ctx.setLineDash([7, 5]);
    ctx.beginPath();
    ctx.moveTo(x(bandStart), y(lastObs.value));
    fc.forEach((p, i) => ctx.lineTo(x(obs.length + i), y(p.p50)));
    ctx.stroke(); ctx.setLineDash([]);
    // Dots & legend.
    fc.forEach((p, i) => {
      ctx.fillStyle = "#a17a21";
      ctx.beginPath(); ctx.arc(x(obs.length + i), y(p.p50), 4, 0, Math.PI * 2); ctx.fill();
    });
    const legend = addText(container, "p", "Solid navy: observed · Dashed gold: P50 forecast · Shaded band: P10–P90 range (" +
      obs[0].label + " → " + fc.at(-1).label + ")");
    legend.className = "chart-dates";
  } else if ((chart.kind === "line_anomaly" || chart.kind === "line") && points.length > 1) {
    const canvas = document.createElement("canvas");
    canvas.width = 760;
    canvas.height = 250;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", chart.label + " by month. Exact values below.");
    container.append(canvas);
    const ctx = canvas.getContext("2d");
    const padL = 62, padR = 24, padT = 24, padB = 30;
    const vals = points.map(p => p.value);
    const minV = chart.unit === "percent" ? 0 : Math.max(0, Math.min(...vals) * 0.85);
    const maxV = chart.unit === "percent" ? 100 : Math.max(minV + 1, Math.max(...vals) * 1.08);
    const x = i => padL + i * (canvas.width - padL - padR) / (points.length - 1);
    const y = v => canvas.height - padB - (v - minV) / (maxV - minV) * (canvas.height - padT - padB);
    ctx.strokeStyle = "#e5dfd5";
    ctx.fillStyle = "#68655e";
    ctx.font = "11px system-ui, sans-serif";
    for (let r = 0; r <= 4; r++) {
      const val = minV + (maxV - minV) * r / 4;
      const py = y(val);
      ctx.beginPath(); ctx.moveTo(padL, py); ctx.lineTo(canvas.width - padR, py); ctx.stroke();
      ctx.fillText(chart.unit === "percent" ? Math.round(val) + "%" : money(Math.round(val)), 4, py + 4);
    }
    // Area fill.
    ctx.fillStyle = "rgba(40, 84, 126, 0.10)";
    ctx.beginPath();
    ctx.moveTo(x(0), canvas.height - padB);
    points.forEach((p, i) => ctx.lineTo(x(i), y(p.value)));
    ctx.lineTo(x(points.length - 1), canvas.height - padB);
    ctx.closePath(); ctx.fill();
    // Line.
    ctx.beginPath(); ctx.lineWidth = 3; ctx.strokeStyle = "#28547e";
    points.forEach((p, i) => i ? ctx.lineTo(x(i), y(p.value)) : ctx.moveTo(x(i), y(p.value)));
    ctx.stroke();
    // Highlight drop anomaly markers in coral/red.
    points.forEach((p, i) => {
      if (p.anomaly) {
        ctx.fillStyle = "#bf3d34";
        ctx.beginPath(); ctx.arc(x(i), y(p.value), 5.5, 0, Math.PI * 2); ctx.fill();
        ctx.font = "bold 10px system-ui, sans-serif";
        ctx.fillText(p.label.slice(5) + " drop", Math.min(x(i) - 18, canvas.width - 68), Math.max(12, y(p.value) - 10));
      }
    });
    const dates = addText(container, "p", points[0].label + " to " + points.at(-1).label +
      (points.some(p => p.anomaly) ? " · Red markers indicate monthly drops" : ""));
    dates.className = "chart-dates";
  } else if (chart.kind === "benchmark_bar" && points.length) {
    const max = Math.max(1, chart.reference_cents || 0, ...points.map(p => p.value));
    const refPct = chart.reference_cents ? (100 * chart.reference_cents / max) : 0;
    const wrap = document.createElement("div");
    wrap.className = "bench-bars";
    for (const point of points) {
      const row = document.createElement("div");
      row.className = "bench-row" + (point.label === "Our listed plan" ? " self" : "");
      addText(row, "span", point.label).className = "bench-label";
      const track = document.createElement("div");
      track.className = "bench-track";
      const fill = document.createElement("i");
      fill.style.width = Math.min(100, 100 * point.value / max) + "%";
      track.append(fill);
      if (refPct > 0) {
        const ref = document.createElement("b");
        ref.className = "bench-ref";
        ref.style.left = Math.min(100, refPct) + "%";
        ref.title = chart.reference_label || "Our plan";
        track.append(ref);
      }
      row.append(track, addText(row, "span", format(point.value)));
      wrap.append(row);
    }
    container.append(wrap);
    if (chart.reference_label) {
      addText(container, "p", "Dashed gold line: " + chart.reference_label).className = "chart-dates";
    }
  } else if (chart.kind === "topic_bars" && points.length) {
    const total = Math.max(1, points.reduce((acc, p) => acc + p.value, 0));
    const wrap = document.createElement("div");
    wrap.className = "topic-bars";
    for (const point of points) {
      const pct = Math.round(100 * point.value / total);
      const row = document.createElement("div");
      row.className = "topic-row";
      addText(row, "span", point.label);
      const track = document.createElement("div");
      track.className = "topic-track";
      const fill = document.createElement("i");
      fill.style.width = pct + "%";
      track.append(fill);
      row.append(track, addText(row, "span", point.value + " (" + pct + "%)"));
      wrap.append(row);
    }
    container.append(wrap);
  } else if (chart.kind === "delta_bar" && points.length) {
    const max = Math.max(1, ...points.map(p => p.value));
    const wrap = document.createElement("div");
    wrap.className = "delta-bars";
    for (const point of points) {
      const delta = point.delta || 0;
      const cls = delta > 0 ? "pos" : delta < 0 ? "neg" : "base";
      const row = document.createElement("div");
      row.className = "delta-row " + cls;
      addText(row, "span", point.label);
      const track = document.createElement("div");
      track.className = "delta-track";
      const fill = document.createElement("i");
      fill.style.width = (100 * point.value / max) + "%";
      track.append(fill);
      const valBox = document.createElement("span");
      valBox.textContent = format(point.value) + (delta ? " (" + (delta > 0 ? "+" : "−") + format(Math.abs(delta)) + ")" : "");
      row.append(track, valBox);
      wrap.append(row);
    }
    container.append(wrap);
  } else {
    const max = chart.unit === "percent" ? 100 : Math.max(1, ...points.map(point => point.value));
    const bars = document.createElement("div");
    bars.className = "evidence-bars";
    for (const point of points) {
      const label = document.createElement("label");
      const bar = document.createElement("progress");
      bar.max = max;
      bar.value = point.value;
      label.append(point.label, bar, format(point.value));
      bars.append(label);
    }
    container.append(bars);
  }

  const values = document.createElement("details");
  addText(values, "summary", "Chart values");
  const list = document.createElement("ul");
  if (chart.kind === "forecast_band" && chart.forecast) {
    for (const p of chart.forecast) {
      addText(list, "li", p.label + " · P10 " + money(p.p10) + " · P50 " + money(p.p50) + " · P90 " + money(p.p90));
    }
  } else {
    for (const point of points) addText(list, "li", point.label + " · " + format(point.value));
  }
  values.append(list);
  container.append(values);
}

function printSources(list, sources) {
  list.replaceChildren();
  for (const source of Object.values(sources)) {
    const row = addText(list, list.tagName === "UL" ? "li" : "p",
      source.kind + " · " + source.name + " · " + source.rows + " rows · imported " + source.imported_at.slice(0,10));
    if (list.tagName === "UL" && source.processing) addText(row, "small", source.processing);
    if (source.url) {
      const link = addText(row, "a", " Open review feed");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
  }
}

async function refreshSources() {
  try {
    const sources = await request("/api/evidence");
    printSources(byId("data-sources"), sources);
    if (!Object.keys(sources).length) {
      addText(byId("data-sources"), "p", "Import monthly revenue or reviews to start.");
    }
    return sources;
  } catch (error) {
    message("data-error", error.message);
    return {};
  }
}

byId("source-form-button").onclick = () => byId("source-dialog").showModal();
datasetForm.elements.kind.onchange = () => {
  const reviewing = datasetForm.elements.kind.value === "reviews";
  byId("source-format").textContent = reviewing ? "CSV columns: date, stars, body." : "CSV columns: month (YYYY-MM), mrr_usd.";
  byId("review-feed").hidden = !reviewing;
};

async function fetchFeed(address) {
  const url = new URL(address);
  if (url.protocol !== "https:" || url.username || url.password) throw Error("Enter a public HTTPS review CSV link.");
  const response = await fetch(url, {
    credentials: "omit", redirect: "error", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(12000),
  });
  if (!response.ok || !response.body) throw Error("Could not open the review page. Upload a CSV export instead.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let csv = "";
  try {
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) {
        csv += decoder.decode();
        return (response.headers.get("content-type") || "").includes("html")
          ? reviewsFromPage(csv) : csv;
      }
      bytes += chunk.value.byteLength;
      if (bytes > 1_000_000) throw Error("Use a CSV under 1 MB.");
      csv += decoder.decode(chunk.value, {stream: true});
    }
  } finally { await reader.cancel(); }
}

function reviewsFromPage(html) {
  // Extract JSON-LD blocks without inserting any remote HTML into the document.
  const blocks = html.matchAll(/<script\b[^>]*\btype\s*=\s*["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script\s*>/gi);
  const rows = new Set();
  const quote = value => '"' + String(value).replaceAll('"', '""') + '"';
  const stack = [];
  for (const block of blocks) {
    try { stack.push(JSON.parse(block[1])); } catch { /* The page may have unrelated malformed metadata. */ }
  }
  while (stack.length) {
    const item = stack.pop();
    if (!item || typeof item !== "object") continue;
    if ([item["@type"]].flat().includes("Review")) {
      const date = typeof item.datePublished === "string" ? item.datePublished.slice(0, 10) : "";
      const stars = Number(item.reviewRating?.ratingValue);
      const body = item.reviewBody;
      if (/^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isInteger(stars) && stars >= 1 && stars <= 5 &&
          Number(item.reviewRating?.bestRating ?? 5) === 5 && typeof body === "string" && body.trim()) {
        rows.add([date, stars, body.trim().slice(0, 4000)].map(quote).join(","));
      }
    }
    for (const value of Object.values(item)) if (value && typeof value === "object") stack.push(value);
  }
  if (!rows.size) throw Error("No dated reviews with 1–5 star ratings were found. Upload a CSV export.");
  return "date,stars,body\n" + [...rows].join("\n");
}

datasetForm.onsubmit = async event => {
  event.preventDefault();
  const button = datasetForm.querySelector("button");
  const {file, kind, link} = datasetForm.elements;
  const inputFile = file.files[0];
  button.disabled = true;
  message("upload-error", "Importing…");
  try {
    const url = kind.value === "reviews" && link.value.trim() ? link.value.trim() : null;
    if (!inputFile && !url) throw Error("Choose a CSV file or enter a review feed link.");
    if (inputFile && inputFile.size > 1_000_000) throw Error("Use a CSV under 1 MB.");
    let csv;
    try { csv = inputFile ? await inputFile.text() : await fetchFeed(url); }
    catch (error) {
      if (error instanceof TypeError) throw Error("This feed could not be read in the browser. Upload a CSV export.");
      throw error;
    }
    await request("/api/evidence/" + kind.value, {csv, url, name: inputFile?.name || new URL(url).hostname});
    byId("source-dialog").close();
    datasetForm.reset();
    datasetForm.elements.kind.onchange();
    byId("data-result").hidden = true;
    await refreshSources();
  } catch (error) {
    message("upload-error", error.message);
  } finally { button.disabled = false; }
};

function pricingLabel(row) {
  if (row.cents != null) return money(row.cents) + "/month";
  const model = row.pricing_model;
  if (model === "usage_based") return "Usage-based pricing";
  if (model === "custom_quote") return "Custom quote";
  if (model === "performance_based") return "Performance-based pricing";
  return "No captured price";
}

function sourceLinkLabel(row) {
  if (row.verification === "user reported") return "User-reported pricing source";
  if (row.verification === "verified web source") return "Verified web source" + (row.source_kind ? " (" + row.source_kind + ")" : "");
  if (row.cents != null || ["usage_based", "custom_quote", "performance_based"].includes(row.pricing_model)) {
    return "Official pricing page";
  }
  return "Source";
}

function renderCompetitors(container, entries) {
  container.replaceChildren();
  if (!entries.length) return;
  addText(container, "h3", "Competitor evidence");
  const list = document.createElement("ul");
  for (const row of entries) {
    const hasObs = row.cents != null || ["usage_based", "custom_quote", "performance_based"].includes(row.pricing_model);
    const detail = hasObs ?
      (row.plan ? " · " + row.plan : "") + " · " + pricingLabel(row) +
      (row.observed_at ? " · checked " + row.observed_at.slice(0, 10) : "") :
      " · possible competitor · no captured price";
    const item = addText(list, "li", row.name + detail + ". ");
    const source = addText(item, "a", sourceLinkLabel(row));
    source.href = hasObs ? row.url : (row.citation || row.url);
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    if (row.summary && row.cents == null) addText(item, "small", row.summary);
    if (row.previous && row.previous.cents != null && row.cents != null) {
      addText(item, "small", "Prior capture " + row.previous.observed_at.slice(0, 10) + " · " +
        money(row.previous.cents) + "/month · " +
        (row.previous.cents === row.cents ? "Same captured price" : "Price differs between captures"));
    }
    if (row.scope) addText(item, "small", row.scope);
  }
  container.append(list);
}
const KIND_LABELS = {
  historical: "Historical & anomalies",
  reviews: "Review breakdown",
  competitors: "Competitor positioning",
  scenario: "What-if scenario",
  forecast: "MRR forecast",
  diagnosis: "Multi-source diagnosis",
};

function appendFormattedItem(li, text) {
  const colon = text.indexOf(":");
  if (colon > 0 && colon <= 42) {
    const label = document.createElement("strong");
    label.textContent = text.slice(0, colon + 1);
    li.append(label, text.slice(colon + 1));
  } else {
    li.textContent = text;
  }
}

function renderAnswerBody(container, result) {
  container.replaceChildren();
  const sections = result.sections || [];
  // Prefer structured sections when the answer matches the fallback bullet format.
  if (sections.length && (!result.answer || result.answer.includes("\n- ") || result.answer.startsWith("- "))) {
    for (const sec of sections) {
      if (!sec.items || !sec.items.length) continue;
      addText(container, "h4", sec.title);
      const ul = document.createElement("ul");
      ul.className = "answer-list";
      for (const item of sec.items) {
        const li = document.createElement("li");
        appendFormattedItem(li, item);
        ul.append(li);
      }
      container.append(ul);
    }
    return;
  }
  const lines = (result.answer || "No answer was returned.").split(/\r?\n/);
  let ul = null;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) { ul = null; continue; }
    if (/^[-*•]\s+/.test(line)) {
      if (!ul) {
        ul = document.createElement("ul");
        ul.className = "answer-list";
        container.append(ul);
      }
      const li = document.createElement("li");
      appendFormattedItem(li, line.replace(/^[-*•]\s+/, ""));
      ul.append(li);
    } else {
      ul = null;
      const isHeading = line.length <= 40 && !/[.!?]$/.test(line) && lines.length > 1;
      addText(container, isHeading ? "h4" : "p", line);
    }
  }
}

function renderReport(result) {
  const pill = byId("question-kind");
  if (pill) {
    const label = KIND_LABELS[result.question_kind];
    pill.textContent = label || "";
    pill.hidden = !label;
  }
  renderAnswerBody(byId("data-answer"), result);
  const noteBox = byId("answer-assumptions");
  if (noteBox) {
    noteBox.replaceChildren();
    const assumptions = result.assumptions || [];
    noteBox.hidden = !assumptions.length;
    if (assumptions.length) {
      addText(noteBox, "strong", "Assumptions & context");
      const ul = document.createElement("ul");
      for (const item of assumptions) addText(ul, "li", item);
      noteBox.append(ul);
    }
  }
  renderCompetitors(byId("competitor-evidence"), result.competitors || []);
  byId("data-result").hidden = false;
  report = result.charts || {};
  const choice = byId("data-chart-choice");
  choice.replaceChildren();
  for (const [id, value] of Object.entries(report)) choice.add(new Option(value.label, id));
  byId("chart-control").hidden = choice.options.length < 2;
  choice.value = result.selected_chart || Object.keys(report)[0] || "";
  choice.onchange();
  message("chart-basis", Object.keys(report).length ? "Open Chart values for the numbers used." : "");
  printSources(byId("used-sources"), result.sources || {});
  showTools("data-trace", [...(result.trace || []), ...(Object.keys(report).length ?
    [{tool: "Chart renderer", detail: "Rendered calculated evidence", status: "completed"}] : [])]);
}
function buildTurnCard(turnQuestion, result) {
  const wrap = document.createElement("div");
  wrap.className = "chat-turn";

  const userBubble = addText(wrap, "div", turnQuestion);
  userBubble.className = "chat-user";

  const card = document.createElement("article");
  card.className = "panel answer-panel chat-assistant";

  const head = document.createElement("div");
  head.className = "row";
  addText(head, "h3", "Power SI");
  const label = KIND_LABELS[result.question_kind];
  if (label) addText(head, "span", label).className = "kind-pill";
  card.append(head);

  const body = document.createElement("div");
  body.className = "answer-body";
  renderAnswerBody(body, result);
  card.append(body);

  const assumptions = result.assumptions || [];
  if (assumptions.length) {
    const noteBox = document.createElement("div");
    noteBox.className = "assumptions-box";
    addText(noteBox, "strong", "Assumptions & context");
    const ul = document.createElement("ul");
    for (const item of assumptions) addText(ul, "li", item);
    noteBox.append(ul);
    card.append(noteBox);
  }

  if (result.competitors && result.competitors.length) {
    const compDiv = document.createElement("div");
    renderCompetitors(compDiv, result.competitors);
    card.append(compDiv);
  }

  const charts = result.charts || {};
  const chartIds = Object.keys(charts);
  if (chartIds.length) {
    const chartBox = document.createElement("div");
    const select = document.createElement("select");
    select.className = "turn-chart-select";
    for (const [id, val] of Object.entries(charts)) select.add(new Option(val.label, id));
    if (chartIds.length > 1) {
      const lbl = document.createElement("label");
      lbl.className = "turn-chart-label";
      lbl.append("Chart ", select);
      card.append(lbl);
    }
    select.value = result.selected_chart || chartIds[0];
    select.onchange = () => { if (charts[select.value]) plot(chartBox, charts[select.value]); };
    card.append(chartBox);
    plot(chartBox, charts[select.value]);
  }

  const details = document.createElement("details");
  addText(details, "summary", "Sources and tools used");
  const traceList = document.createElement("ol");
  for (const item of result.trace || []) {
    addText(traceList, "li", [item.tool, item.detail, item.status].join(" · "));
  }
  details.append(traceList);
  card.append(details);

  wrap.append(card);
  return wrap;
}

function updateLimitNotice(trace = []) {
  const limited = trace.filter(item => item.status === "HTTP 429");
  if (limited.length) {
    const last = trace.slice(trace.indexOf(limited.at(-1)) + 1)
      .find(item => item.tool === "gemini" && item.status === "completed");
    byId("provider-limit").textContent = "Rate limit reached on " + limited.map(item => item.detail).join(", ") +
      (last ? ". Rotated to " + last.detail + "." : ". Local fallback router was used.");
    byId("provider-limit").hidden = false;
  } else if (trace.some(item => item.tool === "gemini")) {
    byId("provider-limit").hidden = true;
  }
}

let activeThreadId = null;

function syncChatControls(threads = []) {
  const select = byId("chat-select");
  const newBtn = byId("new-chat");
  const delBtn = byId("delete-chat");
  newBtn.hidden = !profile;
  select.replaceChildren();
  if (!threads.length) {
    select.hidden = true;
    delBtn.hidden = true;
    return;
  }
  for (const t of threads) {
    const label = t.title + (t.message_count ? " (" + t.message_count + ")" : "");
    select.add(new Option(label, t.id));
  }
  select.hidden = false;
  if (activeThreadId && threads.some(t => t.id === activeThreadId)) {
    select.value = activeThreadId;
  } else {
    activeThreadId = threads[0].id;
    select.value = activeThreadId;
  }
  delBtn.hidden = false;
}

function renderTurns(turns) {
  const thread = byId("chat-thread");
  thread.replaceChildren();
  byId("data-result").hidden = true;
  for (const turn of turns) {
    thread.append(buildTurnCard(turn.question, turn.response));
  }
  thread.hidden = !turns.length;
  if (turns.length) {
    previousQuestion = turns.at(-1).question;
    updateLimitNotice(turns.at(-1).response.trace || []);
  } else {
    previousQuestion = null;
    byId("provider-limit").hidden = true;
  }
}

async function refreshChatList(selectId = null) {
  try {
    const data = await request("/api/chats");
    const threads = data.threads || [];
    if (selectId) activeThreadId = selectId;
    syncChatControls(threads);
    return threads;
  } catch {
    return [];
  }
}

async function openThread(threadId) {
  if (!threadId) {
    renderTurns([]);
    return;
  }
  try {
    const data = await request("/api/chats/" + encodeURIComponent(threadId));
    activeThreadId = threadId;
    byId("chat-select").value = threadId;
    renderTurns(data.turns || []);
  } catch (error) {
    message("message", error.message);
  }
}

window.loadChat = async () => {
  const threads = await refreshChatList();
  if (threads.length) {
    await openThread(activeThreadId || threads[0].id);
  } else {
    activeThreadId = null;
    renderTurns([]);
  }
};

byId("chat-select").onchange = () => openThread(byId("chat-select").value);

byId("new-chat").onclick = () => {
  // Start a fresh unsaved draft; the server creates & auto-titles the thread on first message.
  activeThreadId = null;
  previousQuestion = null;
  byId("chat-thread").replaceChildren();
  byId("chat-thread").hidden = true;
  byId("data-result").hidden = true;
  byId("provider-limit").hidden = true;
  byId("delete-chat").hidden = true;
  question.focus();
};

byId("delete-chat").onclick = async () => {
  if (!activeThreadId) return;
  try {
    const res = await fetch("/api/chats/" + encodeURIComponent(activeThreadId), {method: "DELETE"});
    if (!res.ok) throw new Error("Could not delete this chat.");
    activeThreadId = null;
    await window.loadChat();
    question.focus();
  } catch (error) {
    message("message", error.message);
  }
};

window.askWorkspace = async prompt => {
  const result = await request("/api/analyze", {
    question: prompt,
    previous_question: previousQuestion,
    thread_id: activeThreadId,
  });
  const isNewThread = !activeThreadId;
  activeThreadId = result.thread_id || activeThreadId;
  const thread = byId("chat-thread");
  byId("data-result").hidden = true;
  const card = buildTurnCard(prompt, result);
  thread.append(card);
  thread.hidden = false;
  previousQuestion = prompt;
  question.value = "";
  updateLimitNotice(result.trace || []);
  await refreshChatList(activeThreadId);
  if (isNewThread) byId("delete-chat").hidden = false;
  card.scrollIntoView({behavior: "smooth", block: "nearest"});
};
