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
    throw new Error(detail || "Check your inputs and try again.");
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
  message("applied", caption);
  message("message");
}

function setBusy(busy) {
  for (const control of document.querySelectorAll("#workspace button, #reset-button, #editor button")) {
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
    const answer = await request("/api/ask", {question: prompt});
    if (!answer.simulation) {
      throw new Error(answer.validation_error || answer.interpretation.clarification);
    }
    render(answer.simulation, prompt);
    showResults();
  } catch (error) {
    message("message", error.message + " Showing the last comparison.");
  } finally {
    label.textContent = "Run scenario";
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
  question.value = "";
  render(baseline);
};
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
    showContext(demo.context);
    initTable();
    render(baseline);
    byId("loading").hidden = true;
    byId("workspace").hidden = false;
    resetButton.disabled = false;
  } catch {
    byId("loading").textContent = "Couldn’t load the demo. Check the server connection.";
    byId("retry").hidden = false;
  }
}
byId("retry").onclick = loadDemo;
loadDemo();
