(function () {
  "use strict";
  const TOKEN_KEY = "aether.apiToken";
  const input = document.getElementById("setup-token");
  if (!input) return;
  const fromLink = /^#token=([A-Za-z0-9_\-.~]{8,256})$/.exec(window.location.hash);
  if (fromLink) {
    sessionStorage.setItem(TOKEN_KEY, fromLink[1]);
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  const cards = Array.from(document.querySelectorAll(".setup-card"));
  function toast(message) {
    const node = document.createElement("div");
    node.className = "toast";
    node.appendChild(document.createTextNode(message));
    document.getElementById("toasts").appendChild(node);
    setTimeout(() => node.remove(), 8000);
  }
  function showMetadata(providers) {
    cards.forEach((card) => {
      const info = providers[card.dataset.provider];
      card.querySelector(".setup-status").textContent =
        `${info.configured ? "Configured" : "Not configured"} (source: ${info.source || "none"})`;
      card.querySelectorAll("[data-field-status]").forEach((node) => {
        node.textContent = info.fields[node.dataset.fieldStatus] ? "Set" : "Not set";
      });
    });
  }
  async function request(path, method = "GET", body) {
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (!token) throw new Error("Enter the admin API token and select Connect.");
    let response;
    try {
      response = await fetch(path, {
        method, cache: "no-store", credentials: "same-origin",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (_) {
      throw new Error("AETHER is unreachable.");
    }
    if (response.status === 401) throw new Error("The admin API token was rejected.");
    if (response.status === 422) throw new Error("Invalid fields: check HTTPS endpoints, keys, and versions.");
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Setup request failed.");
    return data;
  }
  async function refresh() {
    try { showMetadata(await request("/setup/providers")); }
    catch (error) { toast(error.message); }
  }
  document.getElementById("setup-connect").addEventListener("click", () => {
    if (input.value) sessionStorage.setItem(TOKEN_KEY, input.value);
    input.value = "";
    refresh();
  });
  document.getElementById("setup-forget").addEventListener("click", () => {
    sessionStorage.removeItem(TOKEN_KEY);
    input.value = "";
    cards.forEach((card) => {
      card.reset();
      card.querySelector(".setup-status").textContent = "Authenticate to view configuration.";
      card.querySelectorAll("[data-field-status]").forEach((node) => { node.textContent = ""; });
    });
    toast("Admin token forgotten.");
  });
  async function act(card, test) {
    const values = {};
    card.querySelectorAll("input[name]").forEach((field) => {
      const clear = Array.from(card.querySelectorAll("[data-clear]"))
        .find((node) => node.dataset.clear === field.name);
      if (clear.checked) values[field.name] = "";
      else if (field.value !== "") values[field.name] = field.value;
    });
    const buttons = card.querySelectorAll("button");
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const path = `/setup/providers/${encodeURIComponent(card.dataset.provider)}`;
      const result = await request(test ? `${path}/test` : path, test ? "POST" : "PUT", values);
      if (test) {
        toast(result.ok ? `Connection succeeded (${result.latency_ms} ms).` :
          `Connection failed: ${result.error_code}.`);
      } else {
        card.reset();
        showMetadata(result);
        toast("Credentials saved. Continue to Build.");
      }
    } catch (error) {
      toast(error.message);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  }
  cards.forEach((card) => {
    card.addEventListener("submit", (event) => { event.preventDefault(); act(card, false); });
    card.querySelector("[data-test]").addEventListener("click", () => act(card, true));
  });
  if (sessionStorage.getItem(TOKEN_KEY)) refresh();
})();
