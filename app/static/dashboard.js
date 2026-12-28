const byId = id => document.getElementById(id);
const askForm = byId("ask");
const question = byId("question");
const dollars = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", trailingZeroDisplay: "stripIfInteger",
});
const money = cents => dollars.format(cents / 100);
let profile;
const integrated = location.pathname === "/desk";
let pageChecks = !integrated;
byId("analytics-links").hidden = !integrated;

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


function setBusy(busy) {
  for (const button of document.querySelectorAll("#ask button, .suggestions button")) button.disabled = busy;
  question.readOnly = busy;
}
const authForm = byId("auth-form");
function authMode(register) {
  byId("profile-fields").disabled = byId("profile-fields").hidden = !register;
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
  const registering = !byId("profile-fields").disabled;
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

for (const button of document.querySelectorAll("[data-close]")) {
  button.onclick = () => button.closest("dialog").close();
}
byId("help-button").onclick = () => byId("explanation").showModal();
for (const button of document.querySelectorAll("[data-question]")) {
  button.onclick = () => { question.value = button.dataset.question; question.focus(); message("message"); };
}
askForm.onsubmit = async event => {
  event.preventDefault();
  if (!profile) { authMode(false); return; }
  const prompt = question.value.trim();
  if (!prompt) return;
  message("message");
  setBusy(true);
  const label = askForm.querySelector("button span");
  label.textContent = "Asking…";
  try { await window.askWorkspace(prompt); }
  catch (error) { message("message", error.message); }
  finally { label.textContent = "Ask"; setBusy(false); }
};
async function loadWorkspace() {
  try {
    if (integrated) pageChecks = (await request("/health")).page_monitor;
    profile = (await request("/api/session")).profile;
    if (profile) {
      byId("company-name").textContent = profile.company;
      byId("brand-name").textContent = profile.company;
      byId("register").hidden = true;
      byId("account").textContent = "Sign out";
      byId("api-settings").hidden = false;
      byId("source-form-button").hidden = false;
      byId("scan").hidden = false;
      message("radar-status", sessionStorage.getItem("notice") || "");
      sessionStorage.removeItem("notice");
      await window.refreshSources();
    } else {
      byId("data-sources").textContent = "Sign in or register to import your workspace data.";
    }
    await loadBenchmarks();
  } catch (error) { message("message", error.message); }
}
function actualPricing(entry) {
  if (entry.cents != null) {
    return money(entry.cents) + "/mo" + (entry.plan && entry.plan !== "Listed plan" ? " · " + entry.plan : "");
  }
  if (entry.pricing_model === "usage_based") {
    return entry.plan && entry.plan !== "Usage-based" ? entry.plan : (entry.summary || "Usage-based");
  }
  if (entry.pricing_model === "performance_based") {
    return entry.plan && entry.plan !== "Performance-based" ? entry.plan : "Pay on recovered revenue";
  }
  if (entry.pricing_model === "custom_quote") {
    return entry.plan && entry.plan !== "Custom quote" ? entry.plan : "Quote / demo required";
  }
  return "No public price captured";
}

function pricingMeta(entry) {
  const hasObs = entry.cents != null || ["usage_based", "custom_quote", "performance_based"].includes(entry.pricing_model);
  if (!hasObs) return "Direct fetch unavailable · record manually or add search key";
  const label = entry.verification === "user reported" ? "User-reported" :
    entry.verification === "verified web source" ? "Verified web source" : "Official pricing page";
  const date = entry.observed_at ? " · " + entry.observed_at.slice(0, 10) : "";
  return label + date;
}

async function loadBenchmarks() {
  const list = byId("benchmarks");
  list.replaceChildren();
  if (!profile) return;
  try {
    const entries = await request("/api/competitors");
    for (const entry of entries) {
      const hasObs = entry.cents != null || ["usage_based", "custom_quote", "performance_based"].includes(entry.pricing_model);
      const card = document.createElement("div");
      card.className = "radar-card";
      const link = document.createElement("a");
      link.href = hasObs ? entry.url : (entry.citation || entry.url);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const name = document.createElement("span");
      name.className = "radar-name";
      name.textContent = entry.name + " ↗";
      const price = document.createElement("strong");
      price.className = hasObs ? "radar-price" : "radar-price missing";
      price.textContent = actualPricing(entry);
      const meta = document.createElement("small");
      meta.textContent = pricingMeta(entry);
      link.append(name, price, meta);
      card.append(link);
      if (!entry.curated) {
        const actions = document.createElement("div");
        actions.className = "radar-actions";
        const fetchBtn = document.createElement("button");
        fetchBtn.textContent = "Fetch";
        fetchBtn.onclick = async () => {
          fetchBtn.disabled = true;
          message("radar-status", "Checking " + entry.name + " pricing online…");
          try {
            const res = await request("/api/competitors/fetch", {source: entry.source});
            await loadBenchmarks();
            message("radar-status", res.status === "updated" ?
              "Updated " + entry.name + " (" + res.observation.pricing_model.replaceAll("_", " ") + ")." :
              "No verified public price found for " + entry.name + ". You can record it manually.");
          } catch (error) { message("radar-status", error.message); }
          finally { fetchBtn.disabled = false; }
        };
        const editBtn = document.createElement("button");
        editBtn.textContent = entry.cents == null ? "Record price" : "Edit price";
        editBtn.onclick = () => window.openPrice(entry);
        if (pageChecks) actions.append(fetchBtn);
        actions.append(editBtn);
        card.append(actions);
      }
      list.append(card);
    }
    byId("refresh-prices").hidden = !pageChecks || !entries.length;
    if (!entries.length) message("radar-status", "No tracked competitors yet. Run a scan.");
  } catch (error) { message("radar-status", error.message); }
}
byId("scan").onclick = async () => {
  message("radar-status", "Scanning the company directory…");
  try {
    const result = await request("/api/competitors/scan", {});
    await loadBenchmarks();
    message("radar-status", result.status + " Added " + result.added + ".");
  } catch (error) { message("radar-status", error.message); }
};
byId("refresh-prices").onclick = async () => {
  message("radar-status", "Reading official pricing pages…");
  try {
    const result = await request("/api/competitors/refresh", {});
    await loadBenchmarks();
    message("radar-status", "Refreshed " + result.updated + " pages." +
      (result.failed.length ? " Previous captures kept for " + result.failed.join(", ") + "." : ""));
  } catch (error) { message("radar-status", error.message); }
};
loadWorkspace();
