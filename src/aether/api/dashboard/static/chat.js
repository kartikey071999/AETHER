// Build page: send a message to AETHER and follow the agents while they work.
// The log is server-rendered markup (every value escaped there); this script only swaps it in.
// The API token stays in sessionStorage and travels solely as the Authorization header.
(function () {
  "use strict";
  const TOKEN_KEY = "aether.apiToken";
  const POLL_MS = 3000;
  const form = document.getElementById("chat-form");
  const textarea = document.getElementById("chat-text");
  const send = document.getElementById("chat-send");
  const status = document.getElementById("chat-status");
  const tokenField = document.getElementById("chat-token-field");
  const tokenInput = document.getElementById("chat-token");
  if (!form || !textarea) {
    return;
  }
  let timer = null;

  // `aether serve` prints a link carrying the token in the fragment (never sent to the server).
  const fromLink = /^#token=([A-Za-z0-9_\-.~]{8,256})$/.exec(window.location.hash);
  if (fromLink) {
    sessionStorage.setItem(TOKEN_KEY, fromLink[1]);
    history.replaceState(null, "", window.location.pathname + window.location.search);
  }

  function token() {
    return sessionStorage.getItem(TOKEN_KEY) || "";
  }

  function showTokenField(show) {
    tokenField.hidden = !show;
    if (show) {
      tokenInput.focus();
    }
  }

  tokenInput.addEventListener("input", () => {
    if (tokenInput.value) {
      sessionStorage.setItem(TOKEN_KEY, tokenInput.value);
    } else {
      sessionStorage.removeItem(TOKEN_KEY);
    }
  });
  showTokenField(!token());

  function log() {
    return document.getElementById("chat-log");
  }

  function currentThread() {
    return new URLSearchParams(window.location.search).get("thread");
  }

  function scrollToEnd() {
    window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
  }

  async function refreshLog() {
    clearTimeout(timer);
    const thread = currentThread();
    if (!thread) {
      return;
    }
    try {
      const response = await fetch(`/dashboard/chat/log?thread=${encodeURIComponent(thread)}`, {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (response.ok) {
        const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
        const fresh = parsed.getElementById("chat-log");
        const current = log();
        if (fresh && current && fresh.outerHTML !== current.outerHTML) {
          // Keep any activity or code panel the user opened or closed in the same state.
          const opened = new Map(
            Array.from(current.querySelectorAll("details[data-key]")).map((d) => [d.dataset.key, d.open]),
          );
          const nearEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
          const adopted = document.importNode(fresh, true);
          adopted.querySelectorAll("details[data-key]").forEach((d) => {
            if (opened.has(d.dataset.key)) {
              d.open = opened.get(d.dataset.key);
            }
          });
          current.replaceWith(adopted);
          if (nearEnd) {
            scrollToEnd();
          }
        }
      }
    } catch (error) {
      /* server restarting: try again on the next tick */
    }
    const live = log() && log().dataset.live === "1";
    timer = setTimeout(refreshLog, live ? POLL_MS : POLL_MS * 5);
  }

  async function submit() {
    const text = textarea.value.trim();
    if (!text) {
      return;
    }
    if (!token()) {
      status.textContent = "Enter the API token to send.";
      showTokenField(true);
      return;
    }
    send.disabled = true;
    status.textContent = "Sending…";
    try {
      const body = { text };
      if (currentThread()) {
        body.thread_id = currentThread();
      }
      const response = await fetch("/chat/messages", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}` },
        body: JSON.stringify(body),
      });
      if (response.status === 401) {
        status.textContent = "The API token was rejected.";
        sessionStorage.removeItem(TOKEN_KEY);
        showTokenField(true);
        return;
      }
      if (response.status === 503) {
        status.textContent = "Sending is disabled: start AETHER with an API token (aether serve).";
        return;
      }
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        status.textContent = typeof detail.detail === "string" ? detail.detail : "The message was refused.";
        return;
      }
      const queued = await response.json();
      textarea.value = "";
      showTokenField(false);
      status.textContent =
        queued.status === "answered" ? "Answered." : "Queued. ORCHESTR is planning…";
      if (currentThread() !== queued.thread_id) {
        history.replaceState(null, "", `/dashboard/chat?thread=${encodeURIComponent(queued.thread_id)}`);
      }
      await refreshLog();
      scrollToEnd();
    } catch (error) {
      status.textContent = "AETHER is unreachable.";
    } finally {
      send.disabled = false;
    }
  }

  const ACTIONS = {
    resume: { done: "Resuming. ORCHESTR is re-planning…" },
    cancel: { done: "Cancelling…", confirm: "Cancel this request? Running work will be stopped." },
  };

  async function control(button) {
    const action = ACTIONS[button.dataset.action];
    const objective = button.dataset.objective;
    if (!action || !objective) {
      return;
    }
    if (action.confirm && !window.confirm(action.confirm)) {
      return;
    }
    if (!token()) {
      status.textContent = "Enter the API token to continue.";
      showTokenField(true);
      return;
    }
    const buttons = button.closest(".obj-controls").querySelectorAll("button");
    buttons.forEach((item) => (item.disabled = true));
    status.textContent = "Sending…";
    try {
      const response = await fetch(
        `/chat/objectives/${encodeURIComponent(objective)}/${encodeURIComponent(button.dataset.action)}`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}` },
          body: "{}",
        },
      );
      if (response.status === 401) {
        status.textContent = "The API token was rejected.";
        sessionStorage.removeItem(TOKEN_KEY);
        showTokenField(true);
      } else if (response.status === 503) {
        status.textContent = "Disabled: start AETHER with an API token (aether serve).";
      } else if (response.status === 409) {
        status.textContent = "This request has changed state; refreshing.";
        await refreshLog();
      } else if (!response.ok) {
        status.textContent = "AETHER refused the request.";
      } else {
        showTokenField(false);
        status.textContent = action.done;
        await refreshLog();
      }
    } catch (error) {
      status.textContent = "AETHER is unreachable.";
    } finally {
      // The log may have been swapped; only re-enable buttons that are still on the page.
      buttons.forEach((item) => (item.disabled = false));
    }
  }

  document.addEventListener("click", (event) => {
    const button = event.target instanceof Element ? event.target.closest("button.obj-action") : null;
    if (button) {
      control(button);
    }
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit();
  });
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      submit();
    }
    // Keep the page's single-key shortcuts from firing while typing.
    event.stopPropagation();
  });
  if (currentThread()) {
    scrollToEnd();
    refreshLog();
  } else {
    textarea.focus();
  }
})();
