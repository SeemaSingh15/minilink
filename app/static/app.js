/**
 * Minimal vanilla JS client for minilink.
 * Zero build step or frontend framework — talks directly to `/api/v1/urls` and `/readyz`.
 * All server-supplied text is rendered via `textContent` to prevent XSS.
 */

const form = document.getElementById("shorten-form");
const urlInput = document.getElementById("url-input");
const aliasInput = document.getElementById("alias-input");
const expirySelect = document.getElementById("expiry-select");
const submitBtn = document.getElementById("submit-btn");
const formError = document.getElementById("form-error");

const resultStrip = document.getElementById("result-strip");
const resultLink = document.getElementById("result-link");
const copyBtn = document.getElementById("copy-btn");
const openBtn = document.getElementById("open-btn");

const linksBody = document.getElementById("links-body");
const totalCount = document.getElementById("total-count");
const refreshBtn = document.getElementById("refresh-btn");

const statusEl = document.getElementById("status-indicator");
const statusText = document.getElementById("status-text");

const statsDrawer = document.getElementById("stats-drawer");
const statsTitle = document.getElementById("stats-title");
const statsContent = document.getElementById("stats-content");
const statsClose = document.getElementById("stats-close");

function showError(message) {
  formError.textContent = message;
  formError.hidden = false;
}

function clearError() {
  formError.textContent = "";
  formError.hidden = true;
}

function formatExpiry(iso) {
  if (!iso) return "never";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatTime(iso) {
  const d = new Date(iso);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

async function checkReadiness() {
  try {
    const res = await fetch("/readyz");
    const data = await res.json();
    statusEl.className = "status";
    if (data.status === "ready") {
      statusEl.classList.add("ok");
      statusText.textContent = "db:ok · cache:ok";
    } else if (data.status === "degraded") {
      statusEl.classList.add("degraded");
      statusText.textContent = "db:ok · cache:degraded";
    } else {
      statusEl.classList.add("down");
      statusText.textContent = "db:unavailable";
    }
  } catch {
    statusEl.className = "status down";
    statusText.textContent = "offline";
  }
}

async function loadLinks() {
  try {
    const res = await fetch("/api/v1/urls?limit=20");
    if (!res.ok) return;
    const data = await res.json();
    totalCount.textContent = `${data.total} ${data.total === 1 ? "link" : "links"}`;
    renderTable(data.items);
  } catch {
    // Keep existing UI intact on transient fetch failure.
  }
}

function renderTable(items) {
  linksBody.innerHTML = "";

  if (!items.length) {
    const tr = document.createElement("tr");
    tr.className = "empty-row";
    const td = document.createElement("td");
    td.colSpan = 5;
    td.textContent = "No links yet. Create one above.";
    tr.appendChild(td);
    linksBody.appendChild(tr);
    return;
  }

  for (const item of items) {
    const tr = document.createElement("tr");

    // Short code cell
    const codeTd = document.createElement("td");
    const link = document.createElement("a");
    link.href = `/${encodeURIComponent(item.short_code)}`;
    link.target = "_blank";
    link.rel = "noopener";
    link.className = "code-link";
    link.textContent = item.short_code;
    codeTd.appendChild(link);
    if (item.is_custom) {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = "alias";
      codeTd.appendChild(tag);
    }

    // Destination cell
    const destTd = document.createElement("td");
    destTd.className = "dest-cell";
    destTd.title = item.original_url;
    destTd.textContent = item.original_url;

    // Click count cell
    const clicksTd = document.createElement("td");
    clicksTd.className = "num";
    clicksTd.textContent = String(item.click_count);

    // Expiry cell
    const expTd = document.createElement("td");
    expTd.className = "mono";
    expTd.textContent = formatExpiry(item.expires_at);

    // Action cell
    const actTd = document.createElement("td");
    actTd.className = "actions-col";
    const actions = document.createElement("span");
    actions.className = "row-actions";

    const statsBtn = document.createElement("button");
    statsBtn.type = "button";
    statsBtn.className = "text-btn";
    statsBtn.textContent = "stats";
    statsBtn.addEventListener("click", () => openStats(item.short_code));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "text-btn danger";
    delBtn.textContent = "del";
    delBtn.addEventListener("click", () => deleteLink(item.short_code));

    actions.append(statsBtn, delBtn);
    actTd.appendChild(actions);

    tr.append(codeTd, destTd, clicksTd, expTd, actTd);
    linksBody.appendChild(tr);
  }
}

async function openStats(code) {
  statsDrawer.hidden = false;
  statsTitle.textContent = `/${code} — analytics`;
  statsContent.textContent = "Loading…";

  try {
    const res = await fetch(`/api/v1/urls/${encodeURIComponent(code)}/stats?recent_limit=10`);
    if (!res.ok) {
      statsContent.textContent = "Could not load analytics.";
      return;
    }
    const data = await res.json();
    statsContent.innerHTML = "";

    const summary = document.createElement("div");
    summary.textContent = `Total clicks: ${data.click_count}  ·  Target: ${data.original_url}`;
    statsContent.appendChild(summary);

    if (!data.recent_clicks.length) {
      const empty = document.createElement("p");
      empty.textContent = "No click events recorded yet. Open the short link to trigger a 302 redirect.";
      statsContent.appendChild(empty);
      return;
    }

    const list = document.createElement("ul");
    list.className = "stats-list";
    for (const ev of data.recent_clicks) {
      const li = document.createElement("li");
      const left = document.createElement("span");
      left.textContent = ev.referer || "(direct)";
      const right = document.createElement("span");
      right.textContent = formatTime(ev.clicked_at);
      li.append(left, right);
      list.appendChild(li);
    }
    statsContent.appendChild(list);
  } catch {
    statsContent.textContent = "Network error loading analytics.";
  }
}

async function deleteLink(code) {
  const res = await fetch(`/api/v1/urls/${encodeURIComponent(code)}`, { method: "DELETE" });
  if (res.ok || res.status === 204) {
    if (!statsDrawer.hidden && statsTitle.textContent.startsWith(`/${code} `)) {
      statsDrawer.hidden = true;
    }
    await loadLinks();
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  resultStrip.hidden = true;

  const payload = { url: urlInput.value.trim() };
  const alias = aliasInput.value.trim();
  if (alias) payload.custom_alias = alias;

  const hours = Number(expirySelect.value);
  if (hours > 0) {
    payload.expires_at = new Date(Date.now() + hours * 3600 * 1000).toISOString();
  }

  submitBtn.disabled = true;
  try {
    const res = await fetch("/api/v1/urls", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    const data = await res.json();
    if (!res.ok) {
      showError(data.detail || "Could not shorten URL.");
      return;
    }

    // Build origin-relative link so UI always works behind proxies or localhost.
    const shortHref = `${window.location.origin}/${data.short_code}`;
    resultLink.href = shortHref;
    resultLink.textContent = shortHref;
    openBtn.href = shortHref;
    resultStrip.hidden = false;

    urlInput.value = "";
    aliasInput.value = "";
    expirySelect.value = "";
    await loadLinks();
  } catch {
    showError("Network error. Is the server running?");
  } finally {
    submitBtn.disabled = false;
  }
});

copyBtn.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(resultLink.textContent);
    const prev = copyBtn.textContent;
    copyBtn.textContent = "Copied";
    setTimeout(() => {
      copyBtn.textContent = prev;
    }, 1200);
  } catch {
    // Fallback silently if clipboard API is unavailable in non-HTTPS context.
  }
});

refreshBtn.addEventListener("click", () => {
  loadLinks();
  checkReadiness();
});

statsClose.addEventListener("click", () => {
  statsDrawer.hidden = true;
});

checkReadiness();
loadLinks();
