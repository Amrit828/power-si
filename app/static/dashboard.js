const byId = id => document.getElementById(id);
const askForm = byId("ask");
const question = byId("question");
const editor = byId("editor");
const manual = byId("manual");
const resetButton = byId("reset-button");
const dollars = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", trailingZeroDisplay: "stripIfInteger",
});
const money = cents => dollars.format(cents / 100);
let baseline;
let current;
let selected;
let demoContext;
let profile;
let diagnosing = false;

const narrow = window.matchMedia("(max-width: 740px)");
const fullPrompt = question.placeholder;
function fitExample() {
  question.placeholder = narrow.matches ? "What if 7 switch to annual?" : fullPrompt;
}
fitExample();
narrow.addEventListener("change", fitExample);

async function request(path, body) {
  const response = await fetch(path, body && {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("The server could not return results. Please try again.");
  }
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    const error = new Error(detail || "Check your inputs and try again.");
    error.trace = data.trace || [];
    throw error;
  }
  return data;
}

function message(id, text = "") {
  byId(id).textContent = text;
  byId(id).hidden = !text;
}

function showChange(id, before, now, note) {
  const card = byId(id);
  card.querySelector("strong").textContent = money(now);
  card.querySelector(".drop span").textContent = Math.round(100 * (before - now) / before) + "%";
  card.querySelector(".previous").textContent = "Down from " + money(before);
  card.querySelector(".event-note span").textContent = note;
  card.querySelector(".bars i:last-child").style.height = (100 * now / before) + "%";
}

function showContext(context) {
  const rival = context.competitor_evidence;
  const lost = context.previous_customers - context.current_customers;
  showChange("revenue", context.previous_mrr_cents, context.current_mrr_cents,
    `${lost} canceled · ${context.current_customers} customers left`);
  showChange("rival", rival.previous_price_cents, rival.current_price_cents,
    `Price cut seen ${rival.first_seen_days_before_drop} days before the drop`);
  byId("evidence").textContent =
    `In this fictional example, agencies account for ${context.agency_cancellations} of ${lost} cancellations. ` +
    `${context.billing_signal} The rival’s price cut is one possible explanation. The timing alone cannot establish the cause.`;
}

function showBenchmark(entry) {
  selected = entry;
  const card = byId("rival");
  const source = byId("source");
  for (const button of byId("benchmarks").children) {
    button.setAttribute("aria-pressed", String(button.dataset.source === entry?.source));
  }
  card.querySelector(".drop").hidden = Boolean(entry);
  card.querySelector(".chart").hidden = Boolean(entry);
  source.hidden = !entry;
  if (!entry) {
    card.querySelector("h2").textContent = "Fictional price cut";
    showContext(demoContext);
    return;
  }
  card.querySelector("h2").textContent = entry.name + " · " + entry.plan;
  card.querySelector("strong").textContent = money(entry.cents) + " / mo";
  card.querySelector(".previous").textContent = entry.scope;
  const previous = entry.previous ? " · Previously " + money(entry.previous.cents) : " · First observation";
  card.querySelector(".event-note span").textContent = "Observed " + entry.observed_at.slice(0, 10) + previous;
  source.href = entry.url;
}

async function loadBenchmarks() {
  try {
    const entries = await request("/api/competitors");
    byId("benchmarks").replaceChildren();
    for (const entry of entries) {
      if (entry.cents == null) {
        const link = document.createElement("a");
        link.href = entry.citation;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = entry.name + " ↗";
        const reason = document.createElement("small");
        reason.textContent = entry.scope;
        link.append(reason);
        byId("benchmarks").append(link);
        continue;
      }
      const button = document.createElement("button");
      button.dataset.source = entry.source;
      button.setAttribute("aria-pressed", "false");
      const amount = document.createElement("strong");
      amount.textContent = money(entry.cents);
      button.append(entry.name, amount);
      button.onclick = async () => {
        setBusy(true);
        try {
          const data = {...current.assumptions, rival_price_cents: entry.cents};
          const result = await request("/api/simulate", data);
          await window.chooseData?.(false);
          switchMode(false);
          showBenchmark(entry);
          question.value = "";
          render(result, "Matching " + entry.name + " · " + entry.plan + " with the current retention assumptions.");
          if (narrow.matches) byId("rival").scrollIntoView({block: "start"});
        } catch (error) {
          message("message", error.message);
        } finally {
          setBusy(false);
        }
      };
      byId("benchmarks").append(button);
    }
    if (!entries.length) message("radar-status", "No matches yet. Try another scan.");
  } catch {
    message("radar-status", "Prices unavailable. Reload to retry.");
  }
}

function initTable() {
  for (const id of ["mrr", "cash", "customers"]) {
    for (const option of baseline.scenarios) {
      const cell = byId(id).insertCell();
      cell.dataset.option = option.scenario;
      cell.append(document.createElement("span"));
      if (id !== "customers") {
        const track = document.createElement("div");
        track.className = "track";
        track.setAttribute("aria-hidden", "true");
        track.append(document.createElement("i"));
        cell.append(track);
      }
    }
  }
}

function updateRow(id, key) {
  const highest = Math.max(...current.scenarios.map(option => option[key]));
  for (const cell of byId(id).querySelectorAll("td")) {
    const value = current.scenarios.find(option => option.scenario === cell.dataset.option)[key];
    cell.querySelector("span").textContent = id === "customers" ? value : money(value);
    if (id !== "customers") {
      cell.classList.toggle("best", value === highest);
      cell.querySelector("i").style.width = (highest ? 100 * value / highest : 0) + "%";
    }
  }
}

function summarize(options) {
  const names = {hold_price: "Holding price", match_rival: "Matching the rival", annual_offer: "The annual offer"};
  const ranked = [...options].sort((a, b) => b.ending_mrr_cents - a.ending_mrr_cents);
  const [first, second] = ranked;
  const gap = first.ending_mrr_cents - second.ending_mrr_cents;
  let lead = `${names[first.scenario]} leads on MRR by ${money(gap)}.`;
  if (!gap) {
    lead = ranked[2].ending_mrr_cents === first.ending_mrr_cents
      ? "All three options have the same MRR."
      : `${names[first.scenario]} and ${names[second.scenario].toLowerCase()} tie for the highest MRR.`;
  }
  const highestCash = Math.max(...options.map(option => option.next_month_cash_cents));
  const winners = options.filter(option => option.next_month_cash_cents === highestCash);
  if (winners.length !== 1) return lead;
  const subject = winners[0] === first && gap ? "It" : names[winners[0].scenario];
  return `${lead} ${subject} brings in the most cash next month at ${money(highestCash)}.`;
}

function render(simulation, caption = "") {
  current = simulation;
  const assumptions = simulation.assumptions;
  byId("hold-term").textContent = money(assumptions.monthly_price_cents) + " / month";
  byId("match-term").textContent = money(assumptions.rival_price_cents) + " / month";
  byId("annual-term").textContent = assumptions.annual_discount_percent + "% off yearly";
  updateRow("mrr", "ending_mrr_cents");
  updateRow("cash", "next_month_cash_cents");
  updateRow("customers", "ending_customers");
  byId("retention").hidden = !caption;
  byId("held").textContent = assumptions.hold_retained + " monthly";
  byId("matched").textContent = assumptions.match_retained + " monthly";
  byId("converted").textContent =
    `${assumptions.annual_signups} annual, ${assumptions.annual_offer_monthly_retained} monthly`;
  byId("summary").textContent = summarize(simulation.scenarios);
  window.showScenarioExplanation?.(simulation);
  message("applied", caption);
  message("message");
}

function setBusy(busy) {
  for (const control of document.querySelectorAll("#workspace button, #reset-button, #editor button, #benchmarks button, #scan, #extra")) {
    control.disabled = busy;
  }
  question.readOnly = busy;
  for (const field of manual.querySelectorAll("input")) field.readOnly = busy;
  byId("results").setAttribute("aria-busy", String(busy));
}

function showResults() {
  if (byId("results").getBoundingClientRect().bottom > window.innerHeight) {
    byId("results").scrollIntoView({block: "nearest"});
  }
}

askForm.addEventListener("submit", async event => {
  event.preventDefault();
  const prompt = question.value.trim();
  if (!prompt) {
    message("message", "Enter a question or choose an example.");
    question.focus();
    return;
  }
  message("message");
  setBusy(true);
  const label = askForm.querySelector("button span");
  label.textContent = "Running…";
  try {
    const answer = await request("/api/ask", {
      question: prompt, benchmark: selected?.source, observed_at: selected?.observed_at,
      mode: diagnosing ? "diagnose" : "auto",
      extra_cancellations: diagnosing ? Number(byId("extra").value) : 0,
    });
    if (answer.diagnosis) {
      byId("extra").value = answer.diagnosis.additional_cancellations;
      switchMode(true, prompt);
      showDiagnosis(answer.diagnosis);
      window.showTools?.("diagnosis-trace", answer.trace);
      return;
    }
    if (!answer.simulation) {
      window.showTools?.("scenario-trace", answer.trace);
      throw new Error(answer.validation_error || answer.interpretation.clarification);
    }
    switchMode(false, prompt);
    render(answer.simulation, prompt + " · " + answer.model);
    window.showTools?.("scenario-trace", answer.trace);
    showResults();
  } catch (error) {
    if (error.trace) window.showTools?.("scenario-trace", error.trace);
    message("message", error.message + " Showing the last comparison.");
  } finally {
    label.textContent = diagnosing ? "Diagnose" : "Run scenario";
    setBusy(false);
  }
});

for (const button of document.querySelectorAll("[data-question]")) {
  button.onclick = () => {
    question.value = button.dataset.question;
    question.focus();
    message("message");
  };
}
resetButton.onclick = () => {
  byId("extra").value = 0;
  switchMode(false);
  showBenchmark(null);
  render(baseline);
};
byId("history-button").onclick = () => byId("history").showModal();
byId("help-button").onclick = () => byId("explanation").showModal();
for (const button of document.querySelectorAll("[data-close]")) {
  button.onclick = () => button.closest("dialog").close();
}
byId("edit").onclick = () => {
  const data = current.assumptions;
  byId("cohort").textContent = `These options apply to ${data.at_risk_customers} at-risk customers. The other ${data.current_customers - data.at_risk_customers} stay at ${money(data.monthly_price_cents)} per month.`;
  for (const field of manual.querySelectorAll("input")) {
    field.value = data[field.name];
    if (field.name !== "annual_discount_percent") field.max = data.at_risk_customers;
  }
  message("manual-error");
  editor.showModal();
};
manual.onsubmit = async event => {
  event.preventDefault();
  const data = {...current.assumptions};
  for (const field of manual.querySelectorAll("input")) data[field.name] = field.valueAsNumber;
  if (data.annual_signups + data.annual_offer_monthly_retained > data.at_risk_customers) {
    message("manual-error", `Annual signups and monthly customers under the annual offer can total at most ${data.at_risk_customers}.`);
    return;
  }
  setBusy(true);
  let result;
  try {
    result = await request("/api/simulate", data);
  } catch (error) {
    message("manual-error", error.message);
    return;
  } finally {
    setBusy(false);
  }
  if (!editor.open) return;
  question.value = "";
  render(result, "Using your edited assumptions.");
  editor.close();
  showResults();
};

async function loadDemo() {
  byId("retry").hidden = true;
  try {
    const demo = await request("/api/demo");
    baseline = demo.simulation;
    demoContext = demo.context;
    profile = demo.profile;
    initAccount();
    window.initEvidence?.();
    showBenchmark(null);
    for (const month of demoContext.history) {
      const row = byId("monthly").insertRow();
      for (const value of [month.month, month.new, month.canceled, month.customers, money(month.mrr_cents)]) {
        row.insertCell().textContent = value;
      }
    }
    initTable();
    render(baseline);
    byId("loading").hidden = true;
    byId("workspace").hidden = false;
    resetButton.disabled = false;
    await loadBenchmarks();
  } catch {
    byId("loading").textContent = "Couldn’t load the demo. Check the server connection.";
    byId("retry").hidden = false;
  }
}
byId("retry").onclick = loadDemo;
const exampleDiagnosis = "What happened to our revenue in December?";
function previewDrop() {
  const extra = Number(byId("extra").value);
  const lost = demoContext.previous_mrr_cents - demoContext.current_mrr_cents +
    extra * baseline.assumptions.monthly_price_cents;
  byId("impact").textContent = "+" + extra + " · " + money(lost) + " total MRR loss";
  byId("diagnosis").hidden = true;
}
byId("extra").oninput = previewDrop;
function switchMode(why, prompt) {
  diagnosing = why;
  byId("what-if").setAttribute("aria-pressed", String(!why));
  byId("why").setAttribute("aria-pressed", String(why));
  byId("shock").hidden = !why;
  byId("results").hidden = why;
  document.querySelector(".suggestions").hidden = why;
  document.querySelector(".basis").hidden = why;
  document.querySelector("#ask-title label").textContent = why ? "Investigate the drop" : "Ask a what-if question";
  askForm.querySelector("button span").textContent = why ? "Diagnose" : "Run scenario";
  question.value = prompt ?? (why ? exampleDiagnosis : "");
  previewDrop();
  message("message");
}
byId("what-if").onclick = () => switchMode(false);
byId("why").onclick = () => switchMode(true);

function showDiagnosis(data) {
  byId("loss").textContent = money(data.previous_mrr_cents) + " → " + money(data.current_mrr_cents) + " MRR";
  byId("explain-loss").textContent = `${data.lost} cancellations cost ${money(data.lost_mrr_cents)} in monthly revenue. Agencies accounted for ${data.agency_losses}, including ${data.additional_cancellations} extra simulated cancellations.`;
  byId("sentiment").replaceChildren();
  for (const row of data.reviews) {
    const line = document.createElement("label");
    const bar = document.createElement("progress");
    bar.max = 100;
    bar.value = row.negative_percent;
    line.append(row.month, bar, `${row.negative} of ${row.total} (${row.negative_percent}%)`);
    byId("sentiment").append(line);
  }
  const complaints = Object.entries(data.reviews[1].complaints).map(([topic, count]) => topic + " (" + count + ")");
  byId("topic").textContent = "December complaints include " + complaints.join(", ") + ". Reviews suggest leads, but cannot establish why people canceled.";
  byId("advice").textContent = data.suggestion;
  byId("method").textContent = "Sentiment uses star ratings and keywords. Suggested by " + (data.model || "local rules (model unavailable)") + ".";
  byId("diagnosis").hidden = false;
  byId("diagnosis").scrollIntoView({block:"nearest"});
}

const authForm = byId("auth-form");
function authMode(register) {
  byId("profile").disabled = byId("profile").hidden = !register;
  byId("auth-title").textContent = register ? "Register your company" : "Sign in";
  authForm.elements.password.autocomplete = register ? "new-password" : "current-password";
  authForm.querySelector("button").textContent = register ? "Create workspace" : "Sign in";
  message("auth-message");
  byId("auth").showModal();
}
byId("register").onclick = () => authMode(true);
byId("account").onclick = async () => {
  if (!profile) return authMode(false);
  try {
    await request("/api/logout", {});
    location.reload();
  } catch (error) { message("message", error.message); }
};
authForm.onsubmit = async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(authForm));
  const registering = !byId("profile").disabled;
  if (registering) {
    data.monthly_cents = Math.round(Number(data.price) * 100);
    delete data.price;
  }
  const submit = authForm.querySelector("button");
  submit.disabled = true;
  message("auth-message", registering ? "Creating workspace and matching competitors…" : "Signing in…");
  try {
    const result = await request(registering ? "/api/register" : "/api/login", data);
    sessionStorage.setItem("notice", result.status);
    location.reload();
  } catch (error) {
    message("auth-message", error.message);
  } finally { submit.disabled = false; }
};
function initAccount() {
  const company = demoContext.company;
  byId("company-name").textContent = company;
  document.querySelector(".brand").lastChild.textContent = company;
  byId("history-title").textContent = company + " · 2026";
  document.querySelector("#history p").textContent = "Synthetic subscriptions at " +
    money(baseline.assumptions.monthly_price_cents) + " per month. Each row shows the month-end balance.";
  if (profile) {
    byId("register").hidden = true;
    byId("account").textContent = "Sign out";
    byId("scan").hidden = false;
    for (const link of document.querySelectorAll(".shop")) link.href += "?company=" + profile.id;
    document.querySelector("aside p").textContent = "Select a price to simulate. Open directory matches to check their fit.";
    message("radar-status", sessionStorage.getItem("notice"));
    sessionStorage.removeItem("notice");
  }
}
byId("scan").onclick = async () => {
  setBusy(true);
  message("radar-status", "Searching the YC directory…");
  try {
    const scan = await request("/api/competitors/scan", {});
    await loadBenchmarks();
    message("radar-status", scan.status + " Added " + scan.added + ".");
    if (selected) showBenchmark(selected);
  } catch (error) { message("radar-status", error.message); }
  finally { setBusy(false); }
};
loadDemo();
