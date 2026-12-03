"use strict";

// 通行碼：本機服務啟動時放在網址 # 後面，存一份在 sessionStorage，重新整理也能用
const TOKEN = (() => {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) sessionStorage.setItem("kuencut-token", m[1]);
  return sessionStorage.getItem("kuencut-token") || "";
})();

const STAGES = [
  ["script", "腳本"], ["footage", "素材"], ["edit", "剪輯"], ["verify", "驗證"], ["export", "輸出"],
];
const NETWORK_ERROR = "連不上 kuencut 背景程式，請關掉視窗重開";

const $ = (id) => document.getElementById(id);

async function api(path, body) {
  let res;
  try {
    res = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers: { "X-Kuencut-Token": TOKEN, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw { message: NETWORK_ERROR };
  }
  let data = {};
  try { data = await res.json(); } catch { /* 留空 */ }
  if (!res.ok) throw { message: data.error || "出了點問題，請再試一次", claude: data.claude };
  return data;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

function showError(id, message) {
  const box = $(id);
  box.textContent = message ? "✕ " + message : "";
  box.hidden = !message;
}

function stepsList(stage, large) {
  const idx = STAGES.findIndex(([key]) => key === stage);
  const ol = el("ol", { class: "steps" + (large ? " steps-large" : ""), "aria-label": "進度" });
  STAGES.forEach(([, label], i) => {
    const li = el("li", {}, (i < idx ? "✓ " : "") + label);
    if (i < idx) li.className = "done";
    if (i === idx) { li.className = "current"; li.setAttribute("aria-current", "step"); }
    ol.append(li);
  });
  return ol;
}

// ── 專案清單 ──
let projects = [];

async function loadProjects() {
  $("projects-loading").hidden = false;
  showError("projects-error", "");
  try {
    projects = (await api("/api/projects")).projects;
    renderProjects();
  } catch (err) {
    showError("projects-error", err.message);
  } finally {
    $("projects-loading").hidden = true;
  }
}

function renderProjects() {
  const list = $("project-list");
  list.replaceChildren();
  $("projects-empty").hidden = projects.length > 0;
  for (const p of projects) {
    if (p.status === "ok") {
      list.append(el("li", {}, el("button", { type: "button", class: "project-open", onclick: () => openProjectView(p) },
        el("span", { class: "project-name" }, p.title),
        stepsList(p.stage, false),
        el("span", { class: "path" }, p.path),
      )));
    } else {
      const reason = p.status === "missing" ? "找不到資料夾" : "專案檔壞了";
      list.append(el("li", {}, el("div", { class: "project-row-static" },
        el("div", {},
          el("span", { class: "project-name" }, p.title),
          el("span", { class: "badge badge-bad" }, "✕ " + reason),
          el("div", { class: "path" }, p.path),
        ),
        el("button", { type: "button", class: "btn btn-secondary btn-small", onclick: (e) => forget(p, e.currentTarget) }, "從清單移除"),
      )));
    }
  }
}

async function forget(p, button) {
  button.disabled = true;
  try {
    await api("/api/projects/forget", { path: p.path });
    await loadProjects();
  } catch (err) {
    button.disabled = false;
    showError("projects-error", err.message);
  }
}

function openProjectView(p) {
  $("project-title").textContent = p.title;
  $("project-steps").replaceWith(Object.assign(stepsList(p.stage, true), { id: "project-steps" }));
  $("project-path").textContent = p.path;
  $("view-list").hidden = true;
  $("view-project").hidden = false;
  $("btn-back").focus();
  document.dispatchEvent(new CustomEvent("kuencut:project-opened", { detail: p }));
}

$("btn-back").addEventListener("click", () => {
  document.dispatchEvent(new CustomEvent("kuencut:project-closed"));
  $("view-project").hidden = true;
  $("view-list").hidden = false;
  loadProjects();
});

// ── 選資料夾：在 kuencut 視窗裡用 Windows 的選資料夾視窗；瀏覽器裡就直接輸入路徑 ──
function canPickFolder() {
  return Boolean(window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder);
}

function syncPickButtons() {
  document.querySelectorAll("[data-pick]").forEach((b) => { b.hidden = !canPickFolder(); });
}
window.addEventListener("pywebviewready", syncPickButtons);
syncPickButtons();

document.querySelectorAll("[data-pick]").forEach((button) => {
  button.addEventListener("click", async () => {
    const input = $(button.dataset.pick);
    button.disabled = true;
    try {
      const picked = await window.pywebview.api.pick_folder(input.value.trim());
      if (picked) { input.value = picked; input.dispatchEvent(new Event("input")); }
    } finally {
      button.disabled = false;
    }
  });
});

document.querySelectorAll("dialog [data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

// ── 新增專案 ──
const LAST_PARENT = "kuencut-last-parent";

function updateNewForm() {
  const title = $("new-title").value.trim();
  const parent = $("new-parent").value.trim().replace(/[\\/]+$/, "");
  $("btn-create").disabled = !title || !parent;
  const preview = $("new-preview");
  preview.hidden = !(title && parent);
  if (!preview.hidden) preview.textContent = "會建立資料夾：" + parent + "\\" + title.replace(/[<>:"/\\|?*]/g, "");
}

$("btn-new").addEventListener("click", () => {
  $("form-new").reset();
  $("new-parent").value = localStorage.getItem(LAST_PARENT) || "";
  showError("new-error", "");
  updateNewForm();
  $("dlg-new").showModal();
  $("new-title").focus();
});
$("new-title").addEventListener("input", updateNewForm);
$("new-parent").addEventListener("input", updateNewForm);

$("form-new").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("btn-create");
  if (button.disabled) return;
  button.disabled = true;
  button.textContent = "建立中…";
  showError("new-error", "");
  const parent = $("new-parent").value.trim();
  try {
    await api("/api/projects", { title: $("new-title").value.trim(), parent });
    localStorage.setItem(LAST_PARENT, parent);
    $("dlg-new").close();
    await loadProjects();
  } catch (err) {
    showError("new-error", err.message);
  } finally {
    button.textContent = "建立專案";
    updateNewForm();
  }
});

// ── 打開既有專案 ──
$("btn-open").addEventListener("click", () => {
  $("form-open").reset();
  showError("open-error", "");
  $("btn-do-open").disabled = true;
  $("dlg-open").showModal();
  $("open-path").focus();
});
$("open-path").addEventListener("input", () => { $("btn-do-open").disabled = !$("open-path").value.trim(); });

$("form-open").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("btn-do-open");
  if (button.disabled) return;
  button.disabled = true;
  showError("open-error", "");
  try {
    const { project } = await api("/api/projects/open", { path: $("open-path").value.trim() });
    $("dlg-open").close();
    await loadProjects();
    openProjectView(project);
  } catch (err) {
    showError("open-error", err.message);
  } finally {
    button.disabled = !$("open-path").value.trim();
  }
});

// ── Claude 連線 ──
const CLAUDE_LOOK = {
  connected: { cls: "ok", icon: "✓", pill: "Claude 已連線" },
  not_logged_in: { cls: "bad", icon: "✕", pill: "Claude 未登入" },
  not_installed: { cls: "bad", icon: "✕", pill: "Claude 沒安裝" },
  error: { cls: "warn", icon: "⚠", pill: "Claude 連線異常" },
};

function renderClaude(st) {
  const look = CLAUDE_LOOK[st.state] || CLAUDE_LOOK.error;
  const pill = $("claude-pill");
  pill.className = "pill pill-" + look.cls;
  pill.querySelector(".pill-icon").textContent = look.icon;
  pill.querySelector(".pill-text").textContent = look.pill;
  const status = $("claude-status");
  status.className = "status status-" + look.cls;
  status.replaceChildren(el("span", { "aria-hidden": "true" }, look.icon), " " + st.message);
  $("claude-fix").hidden = st.state === "connected" || !st.fix;
  $("claude-fix-text").textContent = st.fix || "";
  $("claude-command").textContent = st.command || "";
  $("claude-command").parentElement.hidden = !st.command;
  $("btn-copy").textContent = "複製";
  $("ask-form").hidden = st.state !== "connected";
  $("btn-recheck").disabled = false;
}

async function checkClaude() {
  $("btn-recheck").disabled = true;
  const pill = $("claude-pill");
  pill.className = "pill pill-loading";
  pill.querySelector(".pill-icon").textContent = "…";
  pill.querySelector(".pill-text").textContent = "檢查 Claude 中";
  const status = $("claude-status");
  status.className = "status status-loading";
  status.textContent = "… 檢查中";
  $("claude-fix").hidden = true;
  try {
    renderClaude(await api("/api/claude/status"));
  } catch (err) {
    renderClaude({ state: "error", message: err.message, fix: "", command: "" });
  }
}

$("btn-recheck").addEventListener("click", checkClaude);
$("claude-pill").addEventListener("click", () => {
  $("claude-card").scrollIntoView({ behavior: "smooth", block: "start" });
});

$("btn-copy").addEventListener("click", async () => {
  const text = $("claude-command").textContent;
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const range = document.createRange();
    range.selectNodeContents($("claude-command"));
    getSelection().removeAllRanges();
    getSelection().addRange(range);
    document.execCommand("copy");
  }
  $("btn-copy").textContent = "已複製";
});

$("ask-input").addEventListener("input", () => { $("btn-ask").disabled = !$("ask-input").value.trim(); });

$("ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("btn-ask");
  const message = $("ask-input").value.trim();
  if (!message || button.disabled) return;
  button.disabled = true;
  $("ask-input").disabled = true;
  button.textContent = "等待回覆…";
  showError("ask-error", "");
  $("ask-reply").hidden = true;
  try {
    const { reply } = await api("/api/claude/ask", { message });
    $("ask-reply-text").textContent = reply;
    $("ask-reply").hidden = false;
  } catch (err) {
    if (err.claude && err.claude.state !== "error") renderClaude(err.claude);
    else showError("ask-error", err.message);
  } finally {
    button.textContent = "送出";
    $("ask-input").disabled = false;
    button.disabled = !$("ask-input").value.trim();
  }
});

loadProjects();
checkClaude();
