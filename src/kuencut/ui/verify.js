"use strict";
// LK-05 二次驗證、LK-07 輸出到 Resolve（專案頁下半部）。用 app.js 的 api()、el()、$()、showError()。

let vProject = null; // 目前打開的專案
let vPoll = null;
let vLastFixed = "";
let vWasRunning = false; // 只有親眼看到「修正→重新驗證」跑完，才顯示「已修正」

function fmtSec(s) {
  return (Math.round(s * 10) / 10).toFixed(1) + " 秒";
}

function stopPoll() {
  if (vPoll) { clearTimeout(vPoll); vPoll = null; }
}

async function loadVerify() {
  if (!vProject) return;
  const path = vProject.path;
  try {
    const st = await api("/api/verify?project=" + encodeURIComponent(path));
    if (!vProject || vProject.path !== path) return;
    renderVerify(st);
    if (st.job.state === "running") vPoll = setTimeout(loadVerify, 1000);
  } catch (err) {
    $("verify-loading").hidden = true;
    showError("verify-error", err.message);
  }
}

function renderVerify(st) {
  const job = st.job;
  const running = job.state === "running";
  $("verify-loading").hidden = true;
  $("verify-empty").hidden = st.has_edit_list;
  $("export-card").hidden = !st.has_edit_list;
  const btn = $("btn-verify");
  btn.hidden = !st.has_edit_list;
  btn.disabled = running;
  btn.textContent = running ? "驗證中…" : (st.report ? "重新驗證" : "開始驗證");

  const runLine = $("verify-running");
  runLine.hidden = !running;
  if (running) {
    const lead = job.fixed ? "已修正：" + job.fixed + "。重新驗證中——" : "驗證中——";
    // 修正後重新驗證會沿用上次的逐字稿與 Claude 評語，通常幾秒就好；第一次要轉逐字稿、問 Claude
    runLine.textContent = "… " + lead + (job.step || "準備中") + (job.fixed ? "" : "（大約 1～2 分鐘）");
  }
  showError("verify-error", job.state === "error" ? job.error : "");
  if (job.fixed && job.state === "done" && vWasRunning) vLastFixed = job.fixed;
  vWasRunning = running;
  const done = $("verify-done");
  done.hidden = !(job.state === "done" && vLastFixed);
  done.textContent = "✓ 已修正：" + vLastFixed + "，並重新驗證過了。";

  const r = st.report;
  $("verify-result").hidden = !r;
  $("verify-stale").hidden = !(r && r.stale) || running;
  if (!r) return;
  renderReport(r, running);
}

function renderReport(r, running) {
  const rule = r.issues.filter((i) => i.source !== "claude").length;
  const claude = r.issues.length - rule;
  const summary = $("verify-summary");
  if (!r.issues.length && r.notes.length) {
    // 有沒驗到的部分就不能打勾：不然會以為字幕也對過了
    summary.className = "status status-warn";
    summary.textContent = `⚠ 驗到的部分沒有問題，但有 ${r.notes.length} 項沒驗到（見最下面）`;
  } else if (!r.issues.length) {
    summary.className = "status status-ok";
    summary.textContent = "✓ 沒有發現問題";
  } else {
    summary.className = "status status-warn";
    const parts = [];
    if (rule) parts.push(`找到 ${rule} 個問題`);
    if (claude) parts.push(`Claude 提了 ${claude} 點建議`);
    if (r.notes.length) parts.push(`${r.notes.length} 項沒驗到（見最下面）`);
    summary.textContent = "⚠ " + parts.join("，");
  }
  const review = r.review.summary || r.review.error;
  $("verify-review").hidden = !review;
  $("verify-review-text").textContent = review || "";
  $("verify-review-text").className = r.review.error ? "muted" : "";

  const list = $("verify-issues");
  list.replaceChildren();
  for (const issue of r.issues) {
    const body = el("div", { class: "issue-body" },
      el("p", { class: "issue-problem" },
        issue.source === "claude" ? el("span", { class: "tag" }, "Claude") : null,
        issue.problem),
      el("p", { class: "issue-fix muted" }, "建議：" + issue.suggestion));
    const row = el("li", { class: "issue" }, el("span", { class: "issue-time" }, fmtSec(issue.seconds)), body);
    if (issue.fix) {
      const b = el("button", { type: "button", class: "btn btn-secondary btn-small",
        onclick: (e) => fixIssue(issue, e.currentTarget) }, "修正");
      b.disabled = running || r.stale;
      if (r.stale) b.title = "剪輯改過了，先重新驗證";
      row.append(b);
    }
    list.append(row);
  }
  $("verify-notes").hidden = !r.notes.length;
  $("verify-notes-list").replaceChildren(...r.notes.map((n) => el("li", {}, n)));
}

function hideOldExport() {
  // 剪輯或字幕要變了：之前輸出的檔案不含這次的修改，收起「已輸出」免得拿舊檔去用
  $("export-done").hidden = true;
  lastExport = null;
}

async function startVerify() {
  stopPoll();
  hideOldExport();
  vLastFixed = "";
  $("btn-verify").disabled = true;
  showError("verify-error", "");
  try {
    renderVerify(await api("/api/verify/start", { project: vProject.path }));
    vPoll = setTimeout(loadVerify, 1000);
  } catch (err) {
    showError("verify-error", err.message);
    $("btn-verify").disabled = false;
  }
}

async function fixIssue(issue, button) {
  stopPoll();
  hideOldExport();
  button.disabled = true;
  button.textContent = "修正中…";
  showError("verify-error", "");
  vLastFixed = "";
  try {
    renderVerify(await api("/api/verify/fix", { project: vProject.path, issue: issue.id }));
    $("verify-running").scrollIntoView({ behavior: "smooth", block: "center" }); // 進度訊息在卡片上方，捲過去讓人看到
    vPoll = setTimeout(loadVerify, 1000);
  } catch (err) {
    showError("verify-error", err.message);
    button.textContent = "修正";
    button.disabled = false;
  }
}

$("btn-verify").addEventListener("click", startVerify);

// ── 輸出前提醒（LK-06 的 mp4 輸出也用這個：await kuencutExportReminder(專案資料夾)，回傳 true＝繼續輸出） ──
async function kuencutExportReminder(projectPath) {
  let rem;
  try {
    rem = await api("/api/export/reminder?project=" + encodeURIComponent(projectPath));
  } catch {
    return true; // 提醒拿不到不擋輸出
  }
  if (!rem.remind) return true;
  $("remind-text").textContent = rem.message;
  const dlg = $("dlg-remind");
  return new Promise((resolve) => {
    const finish = (go) => {
      $("btn-remind-go").onclick = null;
      $("btn-remind-back").onclick = null;
      dlg.onclose = null;
      dlg.close();
      if (!go) $("verify-card").scrollIntoView({ behavior: "smooth", block: "start" });
      resolve(go);
    };
    $("btn-remind-go").onclick = () => finish(true);
    $("btn-remind-back").onclick = () => finish(false);
    dlg.onclose = () => finish(false); // 按 Esc 關掉＝不輸出
    dlg.showModal();
    $("btn-remind-back").focus();
  });
}
window.kuencutExportReminder = kuencutExportReminder;

// ── 輸出到 Resolve ──
let lastExport = null;

$("btn-resolve").addEventListener("click", async () => {
  const button = $("btn-resolve");
  button.disabled = true;
  showError("export-error", "");
  try {
    if (!(await kuencutExportReminder(vProject.path))) return;
    button.textContent = "輸出中…";
    lastExport = await api("/api/resolve/export", { project: vProject.path });
    $("export-folder").textContent = lastExport.folder_label;
    $("export-done").hidden = false;
  } catch (err) {
    showError("export-error", err.message);
  } finally {
    button.textContent = "輸出到 Resolve";
    button.disabled = false;
  }
});

async function openExported(path) {
  showError("export-error", "");
  try {
    await api("/api/open", { project: vProject.path, path });
  } catch (err) {
    showError("export-error", err.message);
  }
}
$("btn-open-folder").addEventListener("click", () => lastExport && openExported(lastExport.folder));
$("btn-open-guide").addEventListener("click", () => lastExport && openExported(lastExport.guide));

// ── 專案頁打開／關閉 ──
document.addEventListener("kuencut:project-opened", (e) => {
  stopPoll();
  vProject = e.detail;
  vLastFixed = "";
  vWasRunning = false;
  lastExport = null;
  $("verify-loading").hidden = false;
  for (const id of ["verify-empty", "verify-running", "verify-done", "verify-stale", "verify-result", "btn-verify", "export-card", "export-done"]) {
    $(id).hidden = true;
  }
  showError("verify-error", "");
  showError("export-error", "");
  loadVerify();
});
document.addEventListener("kuencut:project-closed", () => { stopPoll(); vProject = null; });
