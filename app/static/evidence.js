const datasetForm = byId("upload-source");
const keyForm = byId("keys-form");
let report;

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
      .find(item => ["gemini", "openai"].includes(item.tool) && item.status === "completed");
    byId("provider-limit").textContent = "API limit reached for " + limited.map(item => item.detail).join(", ") +
      (last ? ". Continued with " + last.detail + "." : ". Open API settings to check your configured keys.");
    byId("provider-limit").hidden = false;
  } else if (trace.some(item => ["gemini", "openai"].includes(item.tool))) {
    byId("provider-limit").hidden = true;
  }
}

function showScenarioExplanation(simulation) {
  const {assumptions, scenarios, annual_invoice_per_signup_cents: invoice} = simulation;
  const [hold, match, annual] = scenarios;
  const signup = assumptions.annual_signups;
  const totalPrepaid = invoice * signup;
  const gap = match.ending_mrr_cents - annual.ending_mrr_cents;
  const comparison = gap === 0 ? "Matching and annual billing produce the same MRR."
    : (gap > 0 ? "Matching the rival" : "The annual offer") + " produces " +
      money(Math.abs(gap)) + " more MRR than " + (gap > 0 ? "the annual offer." : "matching the rival.");
  byId("simple-answer").textContent =
    hold.ending_customers + " customers stay if you hold price, compared with " +
    match.ending_customers + " if you match and " + annual.ending_customers + " with the annual offer. " +
    comparison + " The " + signup + " assumed annual signups pay " + money(invoice) +
    " each upfront, which adds " + money(totalPrepaid) +
    " to this month's cash. Their subscriptions count toward MRR over 12 months.";
  byId("demo-chart").hidden = true;
  message("plot-status");
  showTools("scenario-trace", [
    {tool: "Demo inputs", detail: "Synthetic subscription ledger and scenario assumptions", status: "loaded"},
    ...(selected ? [{tool: "Competitor radar", detail: selected.url + " · " + selected.observed_at, status: "loaded"}] : []),
    {tool: "Decimal scenario calculator", detail: "Calculated customers, MRR and cash", status: "completed"},
  ]);
}

function plot(container, chart) {
  container.hidden = false;
  container.replaceChildren();
  addText(container, "h3", chart.label);
  const format = chart.unit === "usd_cents" ? money :
    chart.unit === "percent" ? value => value + "%" : value => String(value);
  const points = chart.points;
  if (chart.kind === "line" && points.length > 1) {
    const canvas = document.createElement("canvas");
    canvas.width = 760;
    canvas.height = 240;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", chart.label + " by month. Exact values below.");
    container.append(canvas);
    const context = canvas.getContext("2d");
    const padding = 24;
    const max = Math.max(1, ...points.map(point => point.value));
    const x = index => padding + index * (canvas.width - padding * 2) / (points.length - 1);
    const y = point => canvas.height - padding - point.value / max * (canvas.height - padding * 2);
    context.strokeStyle = "#e5dfd5";
    for (let row = 0; row <= 4; row++) {
      const position = padding + row * (canvas.height - padding * 2) / 4;
      context.beginPath();
      context.moveTo(padding, position);
      context.lineTo(canvas.width - padding, position);
      context.stroke();
    }
    context.beginPath();
    context.lineWidth = 3;
    context.strokeStyle = "#28547e";
    points.forEach((point, index) => {
      if (index) context.lineTo(x(index), y(point));
      else context.moveTo(x(index), y(point));
    });
    context.stroke();
    const dates = addText(container, "p", points[0].label + " to " + points.at(-1).label);
    dates.className = "chart-dates";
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
  for (const point of points) addText(list, "li", point.label + " · " + format(point.value));
  values.append(list);
  container.append(values);
}

byId("suggest-chart").onclick = async () => {
  if (!current) return;
  const button = byId("suggest-chart");
  const simulation = current;
  button.disabled = true;
  message("plot-status", "Choosing what to plot…");
  try {
    const questionText = question.value.trim() || "Compare MRR across these options.";
    const choice = await request("/api/scenario-chart", {question: questionText, mode: "scenario"});
    if (simulation !== current) return;
    const [field, unit, label] = {
      mrr: ["ending_mrr_cents", "usd_cents", "Monthly recurring revenue"],
      cash: ["next_month_cash_cents", "usd_cents", "Cash collected next month"],
      retained: ["ending_customers", "count", "Customers retained"],
    }[choice.chart || "mrr"];
    plot(byId("demo-chart"), {kind: "bar", label, unit,
      points: simulation.scenarios.map((row, index) => ({
        label: ["Hold price", "Match rival", "Annual offer"][index], value: row[field],
      }))});
    const prior = Array.from(byId("scenario-trace").children, item => item.textContent);
    showTools("scenario-trace", choice.trace);
    for (const text of prior.reverse()) {
      const item = document.createElement("li");
      item.textContent = text;
      byId("scenario-trace").prepend(item);
    }
    message("plot-status", choice.error ? "Showing the default MRR chart. " + choice.error : "");
  } catch (error) {
    message("plot-status", error.message);
  } finally {
    button.disabled = false;
  }
};

async function chooseData(real) {
  if (real && !profile) return authMode(true);
  byId("data-result").hidden = true;
  byId("real-workspace").hidden = !real;
  byId("workspace").hidden = real;
  byId("history-button").hidden = real;
  document.querySelector("aside .shop").hidden = real;
  document.querySelector(".period").hidden = real;
  byId("tab-data").setAttribute("aria-pressed", String(real));
  byId("tab-demo").setAttribute("aria-pressed", String(!real));
  document.querySelector(".demo").textContent = real ? "Imported data" : "Synthetic subscriptions";
  const example = byId("example-scenario");
  example.dataset.question = real ? "What if MRR grows 10% from the latest month?" :
    "What if 7 customers take the annual offer at 20% off?";
  example.textContent = real ? "10% MRR growth" : "Annual offer";
  if (real) await refreshSources();
}
byId("tab-data").onclick = () => chooseData(true);
byId("tab-demo").onclick = () => chooseData(false);
window.initEvidence = () => {
  byId("api-settings").hidden = !profile;
  if (profile) refreshSources().then(sources => {
    if (Object.keys(sources).length && byId("tab-data").getAttribute("aria-pressed") === "false") chooseData(true);
  });
};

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

function renderCompetitors(container, entries) {
  container.replaceChildren();
  if (!entries.length) return;
  addText(container, "h3", "Competitor pricing observations");
  const list = document.createElement("ul");
  for (const row of entries) {
    const item = addText(list, "li", row.name + " · " + row.plan + " · " +
      money(row.cents) + "/month · captured " + row.observed_at.slice(0, 10) + ". ");
    const source = addText(item, "a", "Official pricing page");
    source.href = row.url;
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    if (row.previous) {
      const previous = row.previous;
      addText(item, "small", "Prior capture " + previous.observed_at.slice(0, 10) + " · " +
        money(previous.cents) + "/month · " +
        (previous.cents === row.cents ? "Same captured price" : "Price differs between captures"));
    } else {
      addText(item, "small", "First capture");
    }
    if (row.scope) addText(item, "small", row.scope);
  }
  container.append(list);
}

function renderReport(result) {
  const record = result.comparison;
  let explanation = "";
  if (record) {
    const {before, after, delta_cents: delta, delta_percent: percent} = record;
    explanation = "MRR went from " + money(before.mrr_cents) + " in " + before.month + " to " +
      money(after.mrr_cents) + " in " + after.month + ". It " +
      (delta ? (delta < 0 ? "fell" : "rose") + " by " + money(Math.abs(delta)) +
      (percent === null ? "" : " (" + Math.abs(percent) + "%)") : "stayed flat") + ".";
  }
  if (result.scenario) {
    const {from, projected_cents: projected, basis_points: points} = result.scenario;
    explanation = "Using " + from.month + " MRR of " + money(from.mrr_cents) +
      ", a hypothetical " + Math.abs(points / 100) + "% " + (points < 0 ? "decrease" : "increase") +
      " gives " + money(projected) + " in MRR. This calculation assumes the percentage you specified.";
  }
  if (result.reviews?.length) {
    const relevant = record ? result.reviews.filter(row => [record.before.month, record.after.month].includes(row.month)) : result.reviews;
    const review = relevant.at(-1) || result.reviews.at(-1);
    const top = Object.entries(review.topics).sort((left, right) => right[1] - left[1])[0];
    const prefix = relevant.length ? "" : "The uploaded reviews cover different months from these MRR observations. ";
    explanation += (explanation ? " " : "") + prefix + "In " + review.month + ", " + review.negative +
      " of " + review.total + " uploaded reviews were classified negative." +
      (top ? " The most frequent recorded theme in that group was " + top[0] + " (" + top[1] + ")." : "");
    if (relevant.length > 1) {
      const earlier = relevant.at(-2);
      explanation += " In " + earlier.month + ", " + earlier.negative + " of " + earlier.total +
        " reviews were classified negative.";
    }
  }
  const competitors = result.competitors || [];
  if (result.monthly_cents != null && !explanation) {
    explanation = "Your workspace’s listed plan is " + money(result.monthly_cents) +
      "/month. The benchmark uses published USD monthly prices for the listed plans.";
  }
  byId("data-answer").textContent = result.error || explanation;
  byId("answer-title").textContent = result.error ? "Analysis status" :
    result.scenario ? "What-if projection" : result.comparison || result.reviews?.length ?
    "What the data shows" : "Competitor price comparison";
  byId("review-detail").textContent = !result.error && record ? "Revenue totals show the change. Cancellations, downgrades and other causes require a billing breakdown." : "";
  renderCompetitors(byId("competitor-evidence"), competitors);
  byId("data-result").hidden = false;
  report = result.charts || (result.chart ? {scenario: result.chart} : {});
  const choice = byId("data-chart-choice");
  choice.replaceChildren();
  for (const [id, value] of Object.entries(report)) choice.add(new Option(value.label, id));
  byId("chart-control").hidden = choice.options.length < 2;
  choice.value = result.selected_chart || Object.keys(report)[0] || "";
  choice.onchange();
  message("chart-basis", Object.keys(report).length ?
    "Open Chart values for the numbers used." : "");
  printSources(byId("used-sources"), result.sources || {});
  showTools("data-trace", [...(result.trace || []), ...(Object.keys(report).length ?
    [{tool: "Chart renderer", detail: "Rendered supplied values as a trend or comparison", status: "completed"}] : [])]);
}

byId("data-chart-choice").onchange = () => {
  const chart = report[byId("data-chart-choice").value];
  if (chart) plot(byId("data-chart"), chart);
  else byId("data-chart").hidden = true;
};
window.askImported = async (prompt, benchmark) => {
  message("data-error");
  byId("data-result").hidden = true;
  renderReport(await request("/api/analyze", {question: prompt, benchmark}));
};

function showKeyStatus(status) {
  byId("gemini-status").textContent = status.gemini;
  byId("openai-status").textContent = status.openai;
}
byId("api-settings").onclick = async () => {
  byId("keys-dialog").showModal();
  message("keys-result");
  try { showKeyStatus(await request("/api/provider-keys")); }
  catch (error) { message("keys-result", error.message); }
};
async function updateKeys(payload) {
  const buttons = keyForm.querySelectorAll("button");
  for (const button of buttons) button.disabled = true;
  try {
    showKeyStatus(await request("/api/provider-keys", payload));
    keyForm.reset();
    message("keys-result", "API settings updated. Run a question to verify provider access.");
  } catch (error) { message("keys-result", error.message); }
  finally {
    for (const button of buttons) button.disabled = false;
  }
}
keyForm.onsubmit = event => {
  event.preventDefault();
  const keys = Object.fromEntries(new FormData(keyForm));
  updateKeys(Object.fromEntries(Object.entries(keys).filter(([, value]) => value.trim())));
};
byId("clear-keys").onclick = () => updateKeys({gemini: "", openai: ""});
