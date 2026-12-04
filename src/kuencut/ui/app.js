"use strict";

// 通行碼：本機服務啟動時放在網址 # 後面，存一份在 sessionStorage，重新整理也能用
const TOKEN = (() => {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) sessionStorage.setItem("kuencut-token", m[1]);
  return sessionStorage.getItem("kuencut-token") || "";
})();

// 步驟條的五步（LK-08）：key 對應 /api/progress 的欄位，tab 是專案頁的分頁籤
const STEP_DEFS = [
  { key: "script", tab: "tab-script", todo: "定稿腳本", go: "去定稿腳本" },
  { key: "footage", tab: "tab-footage", todo: "放素材", go: "去放素材" },
  { key: "cut", tab: "tab-cut", todo: "剪輯", go: "去剪輯" },
  { key: "verify", tab: "tab-verify", todo: "驗證", go: "去驗證" },
  { key: "versions", tab: "tab-versions", todo: "做版本、輸出 mp4", go: "去做版本" },
];
// 第一個還沒打勾的步驟；全部做完回傳 -1
function nextStepIndex(steps) {
  return steps ? STEP_DEFS.findIndex((d) => !steps[d.key]) : 0;
}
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

// 首頁卡片：一條細進度線＋「下一步：…」
function cardProgress(steps) {
  const next = nextStepIndex(steps);
  const ol = el("ol", { class: "mini-steps", "aria-hidden": "true" });
  STEP_DEFS.forEach((d, i) => ol.append(el("li", { class: steps && steps[d.key] ? "done" : i === next ? "next" : "" })));
  const line = next < 0
    ? el("span", { class: "next-line all-done" }, "✓ 已輸出 mp4")
    : el("span", { class: "next-line" }, "下一步：" + STEP_DEFS[next].todo);
  return [ol, line];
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
        ...cardProgress(p.steps),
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
  $("project-path").textContent = p.path;
  $("view-list").hidden = true;
  $("view-project").hidden = false;
  $("btn-back").focus();
  openScript(p);
  if (window.kuencutWork) window.kuencutWork.open(p);
  document.dispatchEvent(new CustomEvent("kuencut:project-opened", { detail: p }));
}

$("btn-back").addEventListener("click", async () => {
  if (window.kuencutWork && !window.kuencutWork.canLeave()) return;
  await flushSave();
  script.project = null;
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

// ── 腳本頁（LK-02）──
const SECTIONS = ["開頭吸引", "主體", "結尾行動"];
const SHOT_TYPES = [["narration", "口播"], ["broll", "B-roll"], ["photo", "照片"]];
const FIELDS = ["section", "line", "shot_type", "shooting_tip", "est_seconds", "presentation"];
const REELS_MIN = 15;
const REELS_MAX = 60;

const script = {
  project: null, // 目前打開的專案路徑
  rows: [], // 畫面上的列（不含列號）
  busy: false, // Claude 正在處理時鎖住表格與按鈕
  finalUnchanged: false, // 已定稿而且之後沒改過：「定稿」不能按
  saveTimer: null,
  saving: null, // 進行中的存檔
  dirty: false,
};

function fmtSeconds(n) {
  return (Math.round(n * 10) / 10).toString();
}

function showNotice(message, kind = "ok", extra = null) {
  const box = $("sheet-notice");
  box.className = "notice notice-" + kind;
  const icon = kind === "ok" ? "✓" : "⚠";
  box.replaceChildren(el("span", { "aria-hidden": "true" }, icon + " "), message);
  if (extra) box.append(extra);
  box.hidden = !message;
}

async function openScript(p) {
  script.project = p.path;
  script.rows = [];
  // 上一個專案的 Claude 可能還在想：它回來時會因為專案不同而略過，這裡先解鎖
  script.busy = false;
  script.dirty = false;
  script.finalUnchanged = false;
  setSaveStatus("");
  $("refs-loading").hidden = true;
  showError("script-load-error", "");
  showError("sheet-error", "");
  showNotice("");
  $("chat-input").value = "";
  $("script-grid").hidden = true;
  try {
    const st = await api("/api/script/state", { project: p.path });
    if (script.project !== p.path) return;
    $("script-grid").hidden = false;
    applyState(st);
  } catch (err) {
    showError("script-load-error", err.message);
  }
}

function applyState(st, changed = []) {
  script.rows = st.rows.map((r) => Object.fromEntries(FIELDS.map((k) => [k, r[k]])));
  renderChat(st.chat);
  renderRows(changed);
  renderSummary(st);
  renderRefs(st.references, st.references_note);
}

function renderSummary(st) {
  const total = script.rows.reduce((sum, r) => sum + (Number(r.est_seconds) || 0), 0);
  const line = $("sheet-total");
  line.replaceChildren("全片約 ", el("strong", {}, fmtSeconds(total) + " 秒"));
  if (script.rows.length && total < REELS_MIN) line.append(el("span", { class: "hint-warn" }, `⚠ 比 Reels 建議的 ${REELS_MIN}～${REELS_MAX} 秒短`));
  if (total > REELS_MAX) line.append(el("span", { class: "hint-warn" }, `⚠ 比 Reels 建議的 ${REELS_MIN}～${REELS_MAX} 秒長`));
  line.hidden = !script.rows.length;
  if (st) {
    script.finalUnchanged = st.finalized && !st.changed_since_final;
    const fs = $("final-status");
    fs.hidden = !st.finalized;
    if (st.finalized && st.changed_since_final) {
      fs.className = "final-status final-changed";
      fs.textContent = `⚠ 定稿第 ${st.final_version} 版之後有修改，還沒定稿`;
    } else if (st.finalized) {
      fs.className = "final-status final-ok";
      fs.textContent = `✓ 已定稿（第 ${st.final_version} 版）`;
    }
  }
  syncButtons();
}

function syncButtons() {
  const empty = script.rows.length === 0;
  $("btn-final").disabled = script.busy || empty || script.finalUnchanged;
  $("btn-export").disabled = script.busy || empty;
  $("btn-refs").disabled = script.busy || empty;
  $("btn-send").disabled = script.busy || !$("chat-input").value.trim();
  $("chat-input").disabled = script.busy;
  $("sheet-fields").disabled = script.busy;
  $("sheet-empty").hidden = !empty;
}

// ── 對話 ──
function renderChat(messages) {
  const log = $("chat-log");
  log.querySelectorAll(".msg").forEach((m) => m.remove());
  $("chat-empty").hidden = messages.length > 0;
  for (const m of messages) log.append(chatBubble(m));
  log.scrollTop = log.scrollHeight;
}

function chatBubble(m) {
  const mine = m.role === "user";
  const bubble = el("div", { class: "msg " + (mine ? "msg-user" : "msg-claude") },
    el("p", { class: "msg-who" }, mine ? "你" : "Claude"),
    el("p", { class: "msg-text" }, m.text));
  if (m.created) {
    bubble.append(el("p", { class: "msg-changed" }, `✓ 寫好腳本表（${m.changed_rows.length} 列）`));
  } else if (m.changed_rows && m.changed_rows.length) {
    bubble.append(el("p", { class: "msg-changed" }, "✓ 改了第 " + m.changed_rows.join("、") + " 列"));
  }
  if (m.error) bubble.classList.add("msg-error");
  return bubble;
}

function setBusy(busy) {
  script.busy = busy;
  syncButtons();
}

async function sendChat() {
  const message = $("chat-input").value.trim();
  if (!message || script.busy) return;
  await flushSave();
  const log = $("chat-log");
  $("chat-empty").hidden = true;
  const mine = chatBubble({ role: "user", text: message });
  const thinking = el("div", { class: "msg msg-claude msg-thinking" }, el("p", { class: "msg-who" }, "Claude"),
    el("p", { class: "msg-text" }, "正在想…（通常 10～60 秒）"));
  log.append(mine, thinking);
  log.scrollTop = log.scrollHeight;
  $("chat-input").value = "";
  setBusy(true);
  const project = script.project;
  try {
    const st = await api("/api/script/discuss", { project, message });
    if (script.project !== project) return;
    applyState(st, st.changed_rows);
    if (st.changed_rows.length) document.querySelector(`#sheet-rows li[data-row="${st.changed_rows[0]}"]`)?.scrollIntoView({ block: "nearest" });
  } catch (err) {
    if (script.project !== project) return;
    thinking.remove();
    mine.remove();
    $("chat-input").value = message;
    if (err.claude && err.claude.state !== "error") renderClaude(err.claude);
    const fail = chatBubble({ role: "claude", text: "✕ " + err.message + (err.claude && err.claude.fix ? "\n" + err.claude.fix : ""), error: true });
    log.append(fail);
    log.scrollTop = log.scrollHeight;
    $("chat-empty").hidden = log.querySelectorAll(".msg").length > 0;
  } finally {
    if (script.project === project) {
      setBusy(false);
      $("chat-input").focus();
    }
  }
}

$("chat-form").addEventListener("submit", (e) => { e.preventDefault(); sendChat(); });
$("chat-input").addEventListener("input", syncButtons);
$("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    sendChat();
  }
});

// ── 腳本表 ──
function autoGrow(t) {
  t.style.height = "auto";
  t.style.height = t.scrollHeight + 2 + "px";
}

function field(label, control, cls) {
  return el("label", { class: "cell " + (cls || "") }, el("span", { class: "cell-label" }, label), control);
}

function renderRows(changed = []) {
  const list = $("sheet-rows");
  list.replaceChildren();
  let lastSection = null;
  script.rows.forEach((r, i) => {
    const n = i + 1;
    if (r.section !== lastSection) {
      list.append(el("li", { class: "section-head", "aria-hidden": "true" }, r.section || "（沒有段落）"));
      lastSection = r.section;
    }
    const set = (k, v) => { script.rows[i][k] = v; scheduleSave(); };
    const area = (k, ph) => {
      const t = el("textarea", { rows: "1", placeholder: ph });
      t.value = r[k];
      t.addEventListener("input", () => { autoGrow(t); set(k, t.value); });
      requestAnimationFrame(() => autoGrow(t));
      return t;
    };
    const section = el("select", {});
    for (const s of new Set([...SECTIONS, r.section])) section.append(el("option", { value: s }, s));
    section.value = r.section;
    section.addEventListener("change", () => { set("section", section.value); renderRows(); });
    const shot = el("select", {});
    for (const [v, label] of SHOT_TYPES) shot.append(el("option", { value: v }, label));
    shot.value = r.shot_type;
    shot.addEventListener("change", () => set("shot_type", shot.value));
    const secs = el("input", { type: "number", min: "0", step: "0.5", inputmode: "decimal" });
    secs.value = r.est_seconds;
    secs.addEventListener("input", () => {
      const v = secs.value === "" ? 0 : Number(secs.value);
      if (!Number.isFinite(v) || v < 0) return;
      set("est_seconds", v);
      renderSummary();
    });
    const del = el("button", { type: "button", class: "btn btn-text btn-danger-text", "aria-label": `刪除第 ${n} 列` }, "刪除");
    del.addEventListener("click", () => {
      if (!confirm(`刪除第 ${n} 列？\n「${r.line || "（沒有台詞）"}」`)) return;
      script.rows.splice(i, 1);
      renderRows();
      renderSummary();
      scheduleSave(true);
    });
    const li = el("li", { class: "sheet-row" + (changed.includes(n) ? " row-changed" : ""), "data-row": String(n) },
      el("div", { class: "row-top" },
        el("span", { class: "row-no" }, String(n)),
        field("段落", section, "cell-inline"),
        field("畫面", shot, "cell-inline"),
        field("秒數", secs, "cell-inline cell-secs"),
        del),
      field("台詞", area("line", "（沒有台詞）"), "cell-line"),
      el("div", { class: "row-pair" },
        field("拍攝建議", area("shooting_tip", "景別、角度、動作")),
        field("呈現建議", area("presentation", "例：特寫＋放大字卡"))));
    list.append(li);
  });
}

$("btn-add-row").addEventListener("click", () => {
  const last = script.rows[script.rows.length - 1];
  script.rows.push({ section: last ? last.section : SECTIONS[0], line: "", shot_type: "narration", shooting_tip: "", est_seconds: 3, presentation: "" });
  renderRows();
  renderSummary();
  scheduleSave(true);
  const rows = document.querySelectorAll("#sheet-rows .sheet-row");
  rows[rows.length - 1]?.querySelector("textarea")?.focus();
});

function setSaveStatus(text) {
  $("save-status").textContent = text;
}

function scheduleSave(now = false) {
  script.dirty = true;
  script.finalUnchanged = false;
  syncButtons();
  setSaveStatus("有修改，儲存中…");
  clearTimeout(script.saveTimer);
  script.saveTimer = setTimeout(saveRows, now ? 0 : 700);
}

async function saveRows() {
  clearTimeout(script.saveTimer);
  if (!script.dirty || !script.project) return;
  if (script.saving) await script.saving;
  script.dirty = false;
  const project = script.project;
  const rows = script.rows.map((r) => ({ ...r }));
  script.saving = (async () => {
    try {
      const st = await api("/api/script/rows", { project, rows });
      if (script.project !== project) return;
      showError("sheet-error", "");
      if (!script.dirty) setSaveStatus("✓ 已儲存");
      renderSummary(st);
    } catch (err) {
      if (script.project !== project) return;
      script.dirty = true;
      setSaveStatus("");
      showError("sheet-error", "還沒存到：" + err.message);
    } finally {
      script.saving = null;
    }
  })();
  await script.saving;
}

async function flushSave() {
  if (script.dirty) await saveRows();
  else if (script.saving) await script.saving;
}

// ── 定稿、匯出、找參考 ──
async function sheetAction(button, path, busyText, onDone) {
  const label = button.textContent;
  await flushSave();
  if (script.dirty) return; // 存檔失敗，錯誤已經顯示
  showError("sheet-error", "");
  showNotice("");
  button.textContent = busyText;
  setBusy(true);
  const project = script.project;
  try {
    const st = await api(path, { project });
    if (script.project !== project) return;
    renderSummary(st);
    onDone(st);
  } catch (err) {
    if (script.project !== project) return;
    if (err.claude && err.claude.state !== "error") renderClaude(err.claude);
    showError("sheet-error", err.message);
  } finally {
    button.textContent = label;
    if (script.project === project) setBusy(false);
  }
}

$("btn-final").addEventListener("click", () => {
  sheetAction($("btn-final"), "/api/script/finalize", "定稿中…", (st) => {
    showNotice(`已定稿第 ${st.final_version} 版，之後匯入素材、剪輯都照這份。之後還可以再改，改完再按一次定稿。`);
  });
});

$("btn-export").addEventListener("click", () => {
  sheetAction($("btn-export"), "/api/script/export", "匯出中…", (st) => {
    const open = el("button", { type: "button", class: "btn btn-secondary btn-small" }, "打開");
    open.addEventListener("click", async () => {
      try { await api("/api/script/open-checklist", { project: script.project }); } catch (err) { showError("sheet-error", err.message); }
    });
    showNotice("已匯出拍攝清單：" + st.checklist + "　", "ok", open);
  });
});

$("btn-refs").addEventListener("click", () => {
  $("refs").hidden = false;
  $("refs").open = true;
  $("refs-loading").hidden = false;
  $("refs-list").replaceChildren();
  $("refs-note").textContent = "";
  $("refs").scrollIntoView({ block: "nearest" });
  sheetAction($("btn-refs"), "/api/script/references", "找參考中…", (st) => {
    renderRefs(st.references, st.references_note);
  }).finally(() => { $("refs-loading").hidden = true; });
});

function renderRefs(items, note) {
  const list = $("refs-list");
  list.replaceChildren();
  const loading = !$("refs-loading").hidden;
  $("refs").hidden = !loading && !(items && items.length) && !note;
  $("refs-note").textContent = note || "";
  for (const it of items || []) {
    list.append(el("li", {},
      el("a", { href: it.url, target: "_blank", rel: "noopener noreferrer" }, it.title || it.url),
      it.platform ? el("span", { class: "muted small" }, "（" + it.platform + "）") : null,
      el("p", { class: "ref-hook" }, el("span", { class: "muted" }, "開頭："), it.hook)));
  }
}

loadProjects();
checkClaude();
