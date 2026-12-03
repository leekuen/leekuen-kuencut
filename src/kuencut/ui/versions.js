"use strict";
// LK-06 多版本與輸出 mp4（專案頁「版本」分頁）。用 app.js 的 api()、el()、$()、showError()、TOKEN。
(() => {
  let project = null;
  let state = null; // /api/versions 的結果
  let pollTimer = null;
  const exported = {}; // 版本代號 → { mp4, resolve } 這次輸出的檔（重新產生、修正、重新驗證就清掉）
  const fixedNote = {}; // 版本代號 → 剛做完的修正（顯示在卡片上）
  let busyNote = {}; // 版本代號 → 這一版卡片上的錯誤訊息
  let scrollToDone = ""; // 輸出完捲到那一版的「已輸出」

  const mediaUrl = (file, bust) => "/media?path=" + encodeURIComponent(project.path) + "&file="
    + encodeURIComponent(file) + "&token=" + encodeURIComponent(TOKEN) + (bust ? "&v=" + encodeURIComponent(bust) : "");
  const fmtSec = (s) => (Math.round(s * 10) / 10).toFixed(1) + " 秒";

  function stop() { if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; } }

  async function load() {
    if (!project) return;
    const path = project.path;
    try {
      const st = await api("/api/versions?project=" + encodeURIComponent(path));
      if (!project || project.path !== path) return;
      state = st;
      render();
      if (st.job && st.job.state === "running") watch(st.job);
    } catch (err) {
      $("versions-loading").hidden = true;
      showError("versions-error", err.message);
    }
  }

  // ── 背景工作 ──
  function showJob(job) {
    const running = Boolean(job && job.state === "running");
    $("versions-job").hidden = !running;
    if (!running) return;
    $("versions-job-label").textContent = job.label;
    $("versions-job-pct").textContent = Math.round(job.progress * 100) + "%";
    $("versions-job-bar").value = job.progress;
  }

  function running() { return Boolean(state && state.job && state.job.state === "running"); }

  function watch(job, onDone) {
    stop();
    state.job = job;
    render(); // 產生版本時先收起舊的卡片（舊的預覽影片正要被換掉）

    const tick = async () => {
      let j;
      try {
        j = (await api("/api/job?id=" + job.id)).job;
      } catch (err) {
        showError("versions-error", err.message);
        return;
      }
      if (!project) return;
      state.job = j;
      showJob(j);
      if (j.state === "running") { pollTimer = setTimeout(tick, 700); return; }
      if (onDone) onDone(j);
      await load();
      if (j.state === "error") showError("versions-error", j.error);
    };
    pollTimer = setTimeout(tick, 700);
  }

  async function startJob(url, body, onDone) {
    showError("versions-error", "");
    busyNote = {};
    try {
      const res = await api(url, { project: project.path, ...body });
      watch(res.job, onDone);
      // 按鈕常在卡片底下、進度在最上面：捲過去讓人看到已經開始了
      $("versions-job").scrollIntoView({ behavior: "smooth", block: "center" });
      return res;
    } catch (err) {
      showError("versions-error", err.message);
      lock();
      return null;
    }
  }

  function lock() {
    const busy = running() || Boolean(state && state.busy_other);
    for (const b of document.querySelectorAll("#panel-versions button")) b.disabled = busy || b.dataset.stale === "1";
  }

  // ── 畫面 ──
  function render() {
    const st = state;
    $("versions-loading").hidden = true;
    const hasVersions = Boolean(st.meta);
    $("versions-no-cut").hidden = st.has_edit_list || hasVersions;
    $("versions-empty").hidden = !st.has_edit_list || hasVersions || running();
    const btn = $("btn-versions");
    btn.hidden = !st.has_edit_list;
    btn.textContent = hasVersions ? "重新產生版本" : "產生版本";
    btn.className = "btn " + (hasVersions && !st.meta.stale ? "btn-secondary" : "btn-primary");
    $("versions-busy").hidden = !st.busy_other;
    $("versions-busy").textContent = st.busy_other ? `正在${st.busy_other}，做完才能產生或輸出版本。` : "";
    $("versions-stale").hidden = !(hasVersions && st.meta.stale) || running();
    const claudeNote = hasVersions ? st.meta.claude_error : "";
    $("versions-claude").hidden = !claudeNote || running();
    $("versions-claude").textContent = claudeNote ? "⚠ " + claudeNote + "。" : "";
    showJob(st.job);

    const grid = $("versions-grid");
    grid.hidden = !hasVersions || (running() && st.job.kind === "versions");
    if (!grid.hidden) renderCards(grid, st.versions);
    lock();
    if (scrollToDone) {
      const done = grid.querySelector(`[data-card="${scrollToDone}"] .export-done`);
      if (done) done.scrollIntoView({ behavior: "smooth", block: "center" });
      scrollToDone = "";
    }
  }

  function renderCards(grid, versions) {
    // 影片元素留著不重建：正在看的那支不會因為重新整理而跳回開頭
    const old = {};
    for (const v of grid.querySelectorAll("video")) old[v.dataset.version] = v;
    grid.replaceChildren(...versions.map((v) => card(v, old[v.id])));
  }

  function card(v, oldVideo) {
    const head = el("div", { class: "version-head" },
      el("h3", {}, v.name),
      el("span", { class: "muted small" }, fmtSec(v.duration)));

    let video;
    const src = v.preview_ok ? v.preview + "@" + state.meta.created : "";
    if (oldVideo && oldVideo.dataset.src === src) {
      video = oldVideo;
    } else if (v.preview_ok) {
      video = el("video", { controls: "", preload: "metadata", "data-version": v.id, "data-src": src,
        "aria-label": v.name + " 預覽" });
      video.src = mediaUrl(v.preview, state.meta.created);
      video.addEventListener("play", () => { // 一次只播一支：按另一支就切過去比較
        for (const other of document.querySelectorAll("#versions-grid video")) if (other !== video) other.pause();
      });
    } else {
      video = el("div", { class: "version-novideo muted small" }, "這一版沒有預覽影片，請重新產生版本");
    }

    const body = el("div", { class: "version-body" },
      el("ul", { class: "version-diffs" }, ...v.diffs.map((d) => el("li", {}, d))),
      el("p", { class: "version-suits" }, el("span", { class: "reply-label" }, "適合："), v.suits),
      verifyBlock(v));

    const actions = el("div", { class: "actions version-actions" },
      el("button", { type: "button", class: "btn btn-primary btn-small", onclick: () => exportMp4(v) }, "輸出 mp4"),
      el("button", { type: "button", class: "btn btn-secondary btn-small", "data-resolve": "",
        onclick: () => exportResolve(v) }, "輸出到 Resolve"));

    const box = el("article", { class: "version-card", "aria-label": v.name, "data-card": v.id }, head, video, body,
      actions);
    const note = busyNote[v.id];
    if (note) box.append(el("p", { class: "alert" }, note));
    if (fixedNote[v.id]) box.append(el("p", { class: "status status-ok", role: "status" }, fixedNote[v.id]));
    const done = exported[v.id] || {};
    if (done.mp4) box.append(doneBlock(done.mp4, "✓ 影片已輸出到 "));
    if (done.resolve) box.append(doneBlock(done.resolve, "✓ Resolve 時間軸檔（不是影片）已輸出到 "));
    return box;
  }

  function verifyBlock(v) {
    const r = v.report;
    const wrap = el("div", { class: "version-verify" });
    const reverify = el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => verifyAgain(v) },
      r ? "重新驗證" : "驗證這一版");
    if (!r) {
      wrap.append(el("p", { class: "status status-warn" }, "⚠ 這一版還沒驗證"), reverify);
      return wrap;
    }
    const rule = r.issues.filter((i) => i.source !== "claude").length;
    const claude = r.issues.length - rule;
    let text;
    let cls = "status status-warn";
    if (!r.issues.length && !r.notes.length) { text = "✓ 沒有發現問題"; cls = "status status-ok"; }
    else if (!r.issues.length) text = `⚠ 驗到的部分沒有問題，但有 ${r.notes.length} 項沒驗到`;
    else {
      const parts = [];
      if (rule) parts.push(`找到 ${rule} 個問題`);
      if (claude) parts.push(`Claude 提了 ${claude} 點建議`);
      if (r.notes.length) parts.push(`${r.notes.length} 項沒驗到`);
      text = "⚠ " + parts.join("，");
    }
    wrap.append(el("p", { class: cls }, text));
    if (r.stale) wrap.append(el("p", { class: "notice-warn small" }, "⚠ 這一版在驗證之後改過，請重新驗證。"));
    if (r.issues.length || r.notes.length || r.review.summary || r.review.error) {
      const list = el("ul", { class: "issues" }, ...r.issues.map((i) => issueRow(v, i, r.stale)));
      const det = el("details", { class: "version-details" },
        el("summary", {}, "看驗證結果"),
        (r.review.summary || r.review.error)
          ? el("div", { class: "review" }, el("p", { class: "reply-label" }, "Claude 的評語"),
            el("p", { class: r.review.error ? "muted" : "" }, r.review.summary || r.review.error))
          : null,
        list,
        r.notes.length ? el("div", { class: "notes" }, el("p", { class: "small muted" }, "這次沒驗到的部分："),
          el("ul", { class: "small muted" }, ...r.notes.map((n) => el("li", {}, n)))) : null);
      wrap.append(det);
    }
    wrap.append(reverify);
    return wrap;
  }

  function issueRow(v, issue, stale) {
    const row = el("li", { class: "issue" }, el("span", { class: "issue-time" }, fmtSec(issue.seconds)),
      el("div", { class: "issue-body" },
        el("p", { class: "issue-problem" }, issue.source === "claude" ? el("span", { class: "tag" }, "Claude") : null,
          issue.problem),
        el("p", { class: "issue-fix muted" }, "建議：" + issue.suggestion)));
    if (issue.fix) {
      const b = el("button", { type: "button", class: "btn btn-secondary btn-small", onclick: () => fix(v, issue) },
        "修正");
      if (stale) { b.dataset.stale = "1"; b.title = "這一版改過了，先重新驗證"; }
      row.append(b);
    }
    return row;
  }

  function doneBlock(done, lead) {
    const open = el("button", { type: "button", class: "btn btn-secondary btn-small",
      onclick: () => openPath(done.folder) }, "打開資料夾");
    const extra = done.guide ? el("button", { type: "button", class: "btn btn-secondary btn-small",
      onclick: () => openPath(done.guide) }, "看怎麼匯入 Resolve") : null;
    return el("div", { class: "export-done" },
      el("p", { class: "status status-ok", role: "status" }, lead, el("span", { class: "path" }, done.label)),
      el("div", { class: "actions" }, open, extra));
  }

  // ── 動作 ──
  async function remind(v) {
    let rem;
    try {
      rem = await api("/api/versions/reminder?project=" + encodeURIComponent(project.path) + "&version=" + v.id);
    } catch {
      return true; // 提醒拿不到不擋輸出
    }
    if (!rem.remind) return true;
    $("remind-text").textContent = v.name + "：" + rem.message;
    const dlg = $("dlg-remind");
    return new Promise((resolve) => {
      const finish = (go) => {
        $("btn-remind-go").onclick = null;
        $("btn-remind-back").onclick = null;
        dlg.onclose = null;
        dlg.close();
        resolve(go);
      };
      $("btn-remind-go").onclick = () => finish(true);
      $("btn-remind-back").onclick = () => finish(false);
      dlg.onclose = () => finish(false); // 按 Esc 關掉＝不輸出
      dlg.showModal();
      $("btn-remind-back").focus();
    });
  }

  async function exportMp4(v) {
    if (!(await remind(v))) return;
    const done = exported[v.id] = exported[v.id] || {};
    delete done.mp4;
    await startJob("/api/versions/mp4", { version: v.id }, (j) => {
      if (j.state === "done" && j.result) { done.mp4 = j.result; scrollToDone = v.id; }
    });
  }

  async function exportResolve(v) {
    if (!(await remind(v))) return;
    busyNote = {};
    lock();
    const btn = document.querySelector(`[data-card="${v.id}"] [data-resolve]`);
    if (btn) btn.textContent = "輸出中…";
    try {
      const out = await api("/api/versions/resolve", { project: project.path, version: v.id });
      (exported[v.id] = exported[v.id] || {}).resolve = { label: out.folder_label, folder: out.folder, guide: out.guide };
      scrollToDone = v.id;
    } catch (err) {
      busyNote[v.id] = err.message;
    }
    render();
  }

  function forget(vid) { // 這一版要變了：之前輸出的檔、修正訊息都不是新的這一版
    delete exported[vid];
    delete fixedNote[vid];
  }

  async function verifyAgain(v) {
    forget(v.id);
    await startJob("/api/versions/verify", { version: v.id });
  }

  async function fix(v, issue) {
    forget(v.id);
    await startJob("/api/versions/fix", { version: v.id, issue: issue.id }, (j) => {
      if (j.state === "done" && j.result && j.result.fixed) {
        fixedNote[v.id] = `✓ 已修正：${j.result.fixed}，並重新驗證過了。`;
      }
    });
  }

  function confirmRegen() {
    const dlg = $("dlg-regen");
    return new Promise((resolve) => {
      const finish = (go) => {
        $("btn-regen-go").onclick = null;
        $("btn-regen-back").onclick = null;
        dlg.onclose = null;
        dlg.close();
        resolve(go);
      };
      $("btn-regen-go").onclick = () => finish(true);
      $("btn-regen-back").onclick = () => finish(false);
      dlg.onclose = () => finish(false);
      dlg.showModal();
      $("btn-regen-back").focus();
    });
  }

  async function openPath(path) {
    showError("versions-error", "");
    try {
      await api("/api/versions/open", { project: project.path, path });
    } catch (err) {
      showError("versions-error", err.message);
    }
  }

  $("btn-versions").addEventListener("click", async () => {
    if (state && state.meta && !(await confirmRegen())) return;
    for (const k of Object.keys(exported)) forget(k); // 版本要換了：之前輸出的檔不是新版本
    $("btn-versions").disabled = true;
    await startJob("/api/versions/build", {});
  });
  $("tab-versions").addEventListener("click", () => { if (project && !running()) load(); });

  // ── 專案頁打開／關閉 ──
  document.addEventListener("kuencut:project-opened", (e) => {
    stop();
    project = e.detail;
    state = null;
    busyNote = {};
    for (const k of Object.keys(exported)) forget(k);
    for (const k of Object.keys(fixedNote)) delete fixedNote[k];
    $("versions-loading").hidden = false;
    for (const id of ["btn-versions", "versions-job", "versions-busy", "versions-stale", "versions-claude",
      "versions-no-cut", "versions-empty", "versions-grid"]) $(id).hidden = true;
    $("versions-grid").replaceChildren();
    showError("versions-error", "");
    load();
  });
  document.addEventListener("kuencut:project-closed", () => {
    stop();
    for (const v of document.querySelectorAll("#versions-grid video")) v.pause();
    project = null;
  });
})();
