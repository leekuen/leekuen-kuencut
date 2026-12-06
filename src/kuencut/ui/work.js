"use strict";

// 專案頁的「素材」（LK-03）與「剪輯」（LK-04）。共用 app.js 的 api、el、$、showError、STEP_DEFS、nextStepIndex、TOKEN。
(() => {
  const STATUS = {
    shot: { icon: "✓", text: "已拍到", cls: "ok" },
    unsure: { icon: "⚠", text: "對不太上", cls: "warn" },
    missing: { icon: "✕", text: "沒拍到", cls: "bad" },
  };
  const KIND_LABEL = { narration: "口播", broll: "B-roll", photo: "照片" };

  let project = null; // 目前打開的專案
  let footage = null; // /api/footage 的結果
  let cut = null; // /api/cut 的結果
  let changes = emptyChanges(); // 剪輯頁還沒套用的修改
  let pollTimer = null;

  function emptyChanges() {
    return { takes: {}, skip_rows: [], unskip_rows: [], pauses: {}, subs: {}, cards: {} };
  }
  function dirtyCount() {
    return Object.keys(changes.takes).length + changes.skip_rows.length + changes.unskip_rows.length
      + Object.keys(changes.pauses).length + Object.values(changes.subs).reduce((n, m) => n + Object.keys(m).length, 0)
      + Object.keys(changes.cards).length;
  }
  const q = (path) => "path=" + encodeURIComponent(project.path);
  const mediaUrl = (file, bust) => "/media?" + q() + "&file=" + encodeURIComponent(file)
    + "&token=" + encodeURIComponent(TOKEN) + (bust ? "&v=" + bust : "");
  const mmss = (s) => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");

  // ── 分頁籤 ──
  const TABS = [["tab-script", "panel-script"], ["tab-footage", "panel-footage"], ["tab-cut", "panel-cut"],
    ["tab-verify", "panel-verify"], ["tab-versions", "panel-versions"]];
  function selectTab(id) {
    for (const [tab, panel] of TABS) {
      const on = tab === id;
      $(tab).setAttribute("aria-selected", String(on));
      $(tab).tabIndex = on ? 0 : -1;
      $(panel).hidden = !on;
    }
    // 腳本頁填滿視窗高度（左右兩欄各自捲動）；素材與剪輯照內容往下長
    $("view-project").classList.toggle("script-page", id === "tab-script");
    if (id === "tab-cut") loadCut();
    else if (id === "tab-footage") loadFootage();
  }

  // 打開專案時先看哪一頁：有步驟打勾資料（首頁卡片點進來）就開「下一步」那一頁（LK-08）；
  // 沒有的話照進度：還在寫腳本→腳本；素材階段→素材；剪好之後→剪輯；驗證過→驗證與輸出；輸出過 mp4→版本
  function tabForProject(p) {
    if (p.steps) {
      const i = nextStepIndex(p.steps);
      return STEP_DEFS[i < 0 ? STEP_DEFS.length - 1 : i].tab;
    }
    return tabForStage(p.stage);
  }
  function tabForStage(stage) {
    if (stage === "script") return "tab-script";
    if (stage === "footage" || stage === "edit") return "tab-footage";
    if (stage === "verify") return "tab-verify";
    if (stage === "export") return "tab-versions";
    return "tab-cut";
  }
  // 切到別的步驟前：剪輯頁有沒套用的修改要先問（LK-08：步驟條和主按鈕是新的離開入口）
  function currentTab() {
    return TABS.find(([t]) => $(t).getAttribute("aria-selected") === "true")?.[0];
  }
  function goTab(id) {
    if (currentTab() === "tab-cut" && id !== "tab-cut" && dirtyCount()) {
      if (!confirm("剪輯頁還有修改沒套用，離開會丟掉。要離開嗎？")) return false;
      changes = emptyChanges();
      if (cut && cut.result) renderCut(); else updateDirty();
    }
    selectTab(id);
    return true;
  }
  for (const [tab] of TABS) {
    $(tab).addEventListener("click", () => goTab(tab));
    $(tab).addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      const i = TABS.findIndex(([t]) => t === tab);
      const next = TABS[(i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length][0];
      if (goTab(next)) $(next).focus();
    });
  }

  // ── 背景工作的進度 ──
  function showJob(prefix, job) {
    const box = $(prefix + "-job");
    box.hidden = !job || job.state !== "running";
    if (!job) return;
    $(prefix + "-job-label").textContent = job.label;
    $(prefix + "-job-pct").textContent = Math.round(job.progress * 100) + "%";
    $(prefix + "-job-bar").value = job.progress;
  }

  function watchJob(prefix, job, onDone) {
    clearTimeout(pollTimer);
    lockActions(true, prefix);
    showJob(prefix, job);
    const tick = async () => {
      let j;
      try {
        j = (await api("/api/job?id=" + job.id)).job;
      } catch (err) {
        showError(prefix + "-error", err.message);
        lockActions(false);
        return;
      }
      showJob(prefix, j);
      if (j.state === "running") { pollTimer = setTimeout(tick, 500); return; }
      lockActions(false);
      onDone(j);  // 錯誤訊息由 onDone 在重新載入之後顯示
    };
    pollTimer = setTimeout(tick, 500);
  }

  function lockActions(busy, prefix) {
    for (const id of ["btn-import", "btn-cut", "btn-cut-apply"]) $(id).disabled = busy;
    // 正在剪輯時，匯入鈕只是暫停，不要寫「處理中」讓人以為匯入還沒跑完
    $("btn-import").textContent = busy && prefix === "footage" ? "處理中…" : "匯入素材…";
  }

  function refreshSteps() {
    if (window.kuencutFlow) window.kuencutFlow.refresh();
  }

  // ── 素材 ──
  async function loadFootage() {
    $("footage-loading").hidden = footage !== null;
    showError("footage-error", "");
    try {
      footage = await api("/api/footage?" + q());
      renderFootage();
      if (footage.job && footage.job.state === "running") watchJob("footage", footage.job, afterImport);
    } catch (err) {
      showError("footage-error", err.message);
    } finally {
      $("footage-loading").hidden = true;
    }
  }

  async function afterImport(job) {
    await loadFootage();  // 會清掉舊訊息，所以這次的結果要在重新載入之後才顯示
    if (job.state === "error") showError("footage-error", job.error);
    else if (job.state === "done" && job.result && job.result.skipped && job.result.skipped.length) {
      showError("footage-error", "有 " + job.result.skipped.length + " 個沒有匯入：" + job.result.skipped.join("；"));
    }
    refreshSteps();
  }

  function statusBadge(st, unplaced) {
    const s = STATUS[st];
    return el("span", { class: "badge badge-" + s.cls }, s.icon + " " + (unplaced ? "還沒放素材" : s.text));
  }

  // 只缺 B-roll／照片：多半是拍了、匯入了、只是還沒指定放哪一列，不能叫人去補拍
  function onlyVisualMissing(r) {
    return r.status === "missing" && r.lacks.length > 0 && !r.lacks.includes("口播");
  }

  function lackText(r) {
    const parts = [];
    if (r.lacks.includes("口播")) parts.push("缺口播" + (r.shooting_tip ? "｜拍攝建議：" + r.shooting_tip : ""));
    const visual = r.lacks.filter((k) => k !== "口播");
    if (visual.length) {
      parts.push("缺" + visual.join("、") + "（已經拍好匯入的話，到下面「匯入的檔案」把它放到第 " + r.row + " 列）"
        + (r.lacks.includes("口播") || !r.shooting_tip ? "" : "｜拍攝建議：" + r.shooting_tip));
    }
    return parts.join("；");
  }

  function diffLine(parts) {
    const p = el("p", { class: "line" });
    for (const d of parts) {
      if (d.kind === "same") p.append(d.text);
      else if (d.kind === "said") p.append(el("ins", { title: "實際多講或改講的" }, d.text));
      else p.append(el("del", { title: "腳本有、這次沒講" }, d.text));
    }
    return p;
  }

  function renderFootage() {
    const f = footage;
    const hasItems = f.items.length > 0;
    $("drop-zone").hidden = hasItems;
    $("footage-body").hidden = !hasItems;
    if (!hasItems) return;
    const c = f.counts;
    $("footage-summary").replaceChildren(
      ...(f.has_sheet ? [
        el("span", { class: "status-ok" }, "✓ 已拍到 " + c.shot), "　",
        el("span", { class: "status-warn" }, "⚠ 對不太上 " + c.unsure), "　",
        el("span", { class: "status-bad" }, "✕ 還缺 " + c.missing),
      ] : []),
    );
    $("footage-no-sheet").hidden = f.has_sheet;
    if (f.sheet_error) showError("footage-error", "腳本表讀不出來：" + f.sheet_error);

    const missing = f.rows.filter((r) => r.status === "missing");
    $("footage-missing").hidden = missing.length === 0;
    $("footage-missing-list").replaceChildren(...missing.map((r) => el("li", {},
      el("strong", {}, "第 " + r.row + " 列 "), (r.line || "（" + KIND_LABEL[r.shot_type] + "）"),
      el("span", { class: "muted" }, "　" + lackText(r)),
    )));

    // LK-09：上網找來的免費素材標出來源
    const names = Object.fromEntries(f.items.map((i) => [i.id, i.stock ? "免費素材・" + i.stock.provider_label : i.name]));
    $("footage-rows").replaceChildren(...f.rows.map((r) => {
      const li = el("li", { class: "row-item", "data-row": r.row },
        el("div", { class: "row-head" },
          el("span", { class: "row-no" }, String(r.row)),
          statusBadge(r.status, onlyVisualMissing(r)),
          el("span", { class: "muted small" }, KIND_LABEL[r.shot_type] + (r.section ? "・" + r.section : "")),
          r.takes.length > 1 ? el("span", { class: "muted small" }, "講了 " + r.takes.length + " 次") : null,
        ),
        r.diff.length ? diffLine(r.diff) : el("p", { class: "line" }, r.line || "（沒有台詞）"),
        r.status === "unsure" ? el("p", { class: "muted small" }, "講的跟台詞差比較多：對照上面，意思對就不用補拍") : null,
        r.status === "missing" ? el("p", { class: "muted small" }, lackText(r)) : null,
        r.assigned.length ? el("p", { class: "chips" }, ...r.assigned.map((id) => el("span", { class: "chip" }, names[id]))) : null,
      );
      if (r.shot_type !== "narration") {
        li.addEventListener("dragover", (e) => { if (dragItem) { e.preventDefault(); li.classList.add("drop-on"); } });
        li.addEventListener("dragleave", () => li.classList.remove("drop-on"));
        li.addEventListener("drop", (e) => {
          li.classList.remove("drop-on");
          if (!dragItem) return;
          e.preventDefault();
          e.stopPropagation();
          setRow(dragItem, r.row);
        });
      }
      return li;
    }));

    const rowOptions = f.rows.map((r) => [r.row, "第 " + r.row + " 列　" + (r.line || r.shooting_tip).slice(0, 18)]);
    $("footage-items").replaceChildren(...f.items.map((it) => {
      const li = el("li", { class: "item" + (it.status === "missing" ? " item-missing" : "") });
      const head = el("div", { class: "item-head" },
        el("span", { class: "item-name" }, it.name),
        it.stock ? el("span", { class: "chip" }, "免費素材・" + it.stock.provider_label) : null,
        el("span", { class: "muted small" }, it.kind === "photo" ? "照片" : mmss(it.duration)),
        it.status === "missing" ? el("span", { class: "badge badge-bad" }, "✕ 找不到檔案") : null,
        it.status === "changed" ? el("span", { class: "badge badge-warn" }, "⚠ 原始檔被改過") : null,
      );
      const controls = el("div", { class: "item-controls" });
      if (it.kind !== "photo") {
        const sel = el("select", { "aria-label": it.name + " 的類型" },
          ...["narration", "broll"].map((k) => el("option", { value: k }, KIND_LABEL[k])));
        sel.value = it.kind;
        sel.addEventListener("change", () => setKind(it, sel.value));
        controls.append(sel);
      }
      if (it.kind !== "narration" && f.has_sheet) {
        const sel = el("select", { "aria-label": it.name + " 放在哪一列" },
          el("option", { value: "" }, "還沒放到哪一列"),
          ...rowOptions.map(([v, t]) => el("option", { value: String(v) }, t)));
        sel.value = it.row ? String(it.row) : "";
        sel.addEventListener("change", () => setRow(it.id, sel.value ? Number(sel.value) : null));
        controls.append(sel);
        li.draggable = true;
        li.addEventListener("dragstart", (e) => { dragItem = it.id; e.dataTransfer.setData("text/plain", it.id); });
        li.addEventListener("dragend", () => { dragItem = null; });
      } else if (it.kind === "narration") {
        controls.append(el("span", { class: "muted small" }, it.transcribed ? "已轉逐字稿，自動對到句子" : "還沒轉逐字稿"));
      }
      if (it.status === "missing") {
        controls.append(el("button", { type: "button", class: "btn btn-secondary btn-small", onclick: () => openRelink(it) }, "重新指定位置…"));
      }
      controls.append(el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => removeItem(it) }, "從專案拿掉"));
      li.append(head, controls);
      return li;
    }));
    document.dispatchEvent(new CustomEvent("kuencut:footage-rendered", { detail: f }));  // LK-09 找免費素材接在這之後畫
  }

  let dragItem = null;

  async function setRow(id, row) {
    try {
      footage = { ...(await api("/api/footage/row", { path: project.path, id, row })), job: null };
      renderFootage();
    } catch (err) { showError("footage-error", err.message); }
  }

  async function setKind(it, kind) {
    try {
      const res = await api("/api/footage/kind", { path: project.path, id: it.id, kind });
      if (res.job) watchJob("footage", res.job, afterImport);
      else { footage = { ...res, job: null }; renderFootage(); }
    } catch (err) { await loadFootage(); showError("footage-error", err.message); }
  }

  async function removeItem(it) {
    if (!confirm("把「" + it.name + "」從這個專案拿掉？原始檔不會被刪。")) return;
    try {
      footage = { ...(await api("/api/footage/remove", { path: project.path, id: it.id })), job: null };
      renderFootage();
    } catch (err) { showError("footage-error", err.message); }
  }

  // 匯入
  function canPick() { return Boolean(window.pywebview && window.pywebview.api && window.pywebview.api.pick_files); }

  async function startImport(files) {
    showError("footage-error", "");
    try {
      const { job } = await api("/api/footage/import", { path: project.path, files });
      watchJob("footage", job, afterImport);
      return true;
    } catch (err) {
      showError("footage-error", err.message);
      return false;
    }
  }

  $("btn-import").addEventListener("click", () => {
    $("form-import").reset();
    showError("import-error", "");
    $("btn-do-import").disabled = true;
    $("import-pickers").hidden = !canPick();
    $("dlg-import").showModal();
    (canPick() ? $("btn-pick-files") : $("import-paths")).focus();
  });
  const importPaths = () => $("import-paths").value.split(/\r?\n/).map((s) => s.trim().replace(/^"|"$/g, "")).filter(Boolean);
  $("import-paths").addEventListener("input", () => { $("btn-do-import").disabled = importPaths().length === 0; });
  function addPaths(paths) {
    const now = importPaths();
    $("import-paths").value = [...now, ...paths.filter((p) => !now.includes(p))].join("\n");
    $("import-paths").dispatchEvent(new Event("input"));
  }
  $("btn-pick-files").addEventListener("click", async () => addPaths(await window.pywebview.api.pick_files()));
  $("btn-pick-folder").addEventListener("click", async () => {
    const p = await window.pywebview.api.pick_folder("");
    if (p) addPaths([p]);
  });
  $("form-import").addEventListener("submit", async (e) => {
    e.preventDefault();
    const files = importPaths();
    if (!files.length) return;
    $("btn-do-import").disabled = true;
    if (await startImport(files)) $("dlg-import").close();
    else $("btn-do-import").disabled = false;
  });

  // 拖進視窗：kuencut 視窗（pywebview）會把完整路徑交給 window.kuencutDropped
  document.addEventListener("dragover", (e) => {
    if (!$("view-project").hidden && !$("panel-footage").hidden && !dragItem) {
      e.preventDefault();
      $("panel-footage").classList.add("dragging");
    }
  });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("panel-footage").classList.remove("dragging"); });
  document.addEventListener("drop", (e) => {
    $("panel-footage").classList.remove("dragging");
    if ($("view-project").hidden || $("panel-footage").hidden || dragItem) return;
    e.preventDefault();
    if (!window.pywebview) showError("footage-error", "瀏覽器裡拖進來拿不到檔案位置，請按「匯入素材…」輸入位置");
  });
  window.kuencutDropped = (paths) => {
    if (!project || $("view-project").hidden || $("panel-footage").hidden) return;
    if ($("btn-import").disabled) { showError("footage-error", "上一批還在處理，等它做完再拖進來"); return; }
    startImport(paths);
  };

  // 重新指定位置
  let relinkItem = null;
  function openRelink(it) {
    relinkItem = it;
    $("form-relink").reset();
    $("relink-name").textContent = "原本在：" + it.original;
    showError("relink-error", "");
    $("btn-do-relink").disabled = true;
    $("btn-pick-relink").hidden = !canPick();
    $("dlg-relink").showModal();
    $("relink-path").focus();
  }
  $("relink-path").addEventListener("input", () => { $("btn-do-relink").disabled = !$("relink-path").value.trim(); });
  $("btn-pick-relink").addEventListener("click", async () => {
    const picked = await window.pywebview.api.pick_files();
    if (picked && picked[0]) { $("relink-path").value = picked[0]; $("relink-path").dispatchEvent(new Event("input")); }
  });
  $("form-relink").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("btn-do-relink").disabled = true;
    try {
      footage = { ...(await api("/api/footage/relink", { path: project.path, id: relinkItem.id, file: $("relink-path").value.trim() })), job: null };
      $("dlg-relink").close();
      renderFootage();
    } catch (err) {
      showError("relink-error", err.message);
      $("btn-do-relink").disabled = false;
    }
  });

  // ── 剪輯 ──
  async function loadCut() {
    showError("cut-error", "");
    try {
      cut = await api("/api/cut?" + q());
      cut.loadedAt = cut.job && cut.job.kind === "cut" ? cut.job.id : "";
      renderCut();
      if (cut.job && cut.job.state === "running" && cut.job.kind === "cut") watchJob("cut", cut.job, afterCut);
    } catch (err) {
      showError("cut-error", err.message);
    }
  }

  async function afterCut(job) {
    if (job.state === "done") changes = emptyChanges();
    await loadCut();
    if (job.state === "error") showError("cut-error", job.error);
    refreshSteps();
  }

  async function startCut() {
    showError("cut-error", "");
    try {
      if (dirtyCount()) {
        const cards = Object.entries(changes.cards).map(([id, e]) => ({ id, ...e }));
        await api("/api/cut/choices", { path: project.path, changes: { ...changes, cards } });
        changes.cards = {};  // 圖卡已經存好了（剪輯失敗也不用再送一次）
      }
      const { job } = await api("/api/cut/build", { path: project.path });
      watchJob("cut", job, afterCut);
    } catch (err) {
      showError("cut-error", err.message);
    }
  }
  $("btn-cut").addEventListener("click", startCut);
  $("btn-cut-apply").addEventListener("click", startCut);
  $("btn-cut-discard").addEventListener("click", () => {
    const n = dirtyCount();
    if (n > 1 && !confirm("放棄這 " + n + " 處修改？改過的字幕、圖卡和選擇會回到上次預覽的樣子。")) return;
    changes = emptyChanges();
    renderCut();
  });

  function updateDirty() {
    const n = dirtyCount();
    $("cut-apply-bar").hidden = n === 0;
    $("btn-cut").hidden = n > 0;  // 有沒套用的修改時，用底下那顆「套用並重新產生預覽」
    $("cut-dirty-text").textContent = "有 " + n + " 處修改還沒套用";
  }

  function renderCut() {
    const r = cut.result;
    $("cut-empty").hidden = Boolean(r);
    $("cut-body").hidden = !r;
    $("btn-cut").textContent = r ? "重新產生預覽" : "開始剪輯";
    updateDirty();
    if (!r) return;
    renderCards();
    // 預覽換了才重新載入影片（改選項時重畫畫面，不能把正在播的影片洗掉）
    const key = r.preview ? r.duration + "-" + r.clips + "-" + r.subtitles + "-" + (cut.loadedAt || "") : "";
    const video = $("cut-video");
    if (r.preview && video.dataset.key !== key) {
      video.src = mediaUrl(r.preview, Date.now());
      video.dataset.key = key;
    }
    const p = r.pauses;
    $("cut-summary").replaceChildren(
      el("strong", {}, "長度 " + mmss(r.duration)),
      "　用到腳本 " + r.rows.length + " 列・字幕 " + r.subtitles + " 行・剪掉停頓 " + (p.cut_sure + p.cut_unsure) + " 處（省 " + p.saved + " 秒）",
    );
    const skipped = r.skipped_rows;
    $("cut-skipped").hidden = skipped.length === 0;
    $("cut-skipped").textContent = "沒剪進去：" + skipped.map((s) => "第 " + s.row + " 列（" + s.reason + "）").join("、");

    // 要你決定的：拿不準的重錄與停頓，附片段可以聽
    const reviews = r.reviews.filter((v) => v.kind === "take" || isPause(v));
    $("cut-reviews-box").hidden = reviews.length === 0;
    $("cut-reviews").replaceChildren(...reviews.map((v) => {
      const done = v.kind === "pause-done" ? "（你選了：" + (v.choice === "keep" ? "留著" : "剪掉") + "）" : "";
      const li = el("li", { class: "review" + (done ? " review-done" : "") }, el("p", { class: "review-title" }, v.text, done ? el("span", { class: "muted small" }, done) : null));
      const name = "rv-" + v.id;
      v.options.forEach((o, k) => {
        const current = currentChoice(v);
        const input = el("input", { type: "radio", name, value: o.value, id: name + "-" + k });
        input.checked = current === o.value;
        input.addEventListener("change", () => { setChoice(v, o.value); });
        const label = el("label", { for: name + "-" + k, class: "option" }, input, " " + o.label);
        li.append(label);
        if (v.kind === "take") li.append(clip(v.id, k));
      });
      if (isPause(v)) li.append(el("p", { class: "muted small" }, "原片前後幾秒，聽聽看這個停頓自然嗎："), clip(v.id, 0));
      return li;
    }));

    const skippedRows = new Set(skipped.filter((s) => s.reason.startsWith("你標了")).map((s) => s.row));
    const takeReviews = Object.fromEntries(r.reviews.filter((v) => v.id.startsWith("take:")).map((v) => [v.row, v]));
    $("cut-rows").replaceChildren(...[...r.rows, ...skipped.filter((s) => skippedRows.has(s.row)).map((s) => ({ row: s.row, line: "", subtitles: [], skipped: true }))]
      .sort((a, b) => a.row - b.row).map((row) => {
        const off = row.skipped ? !changes.unskip_rows.includes(row.row) : changes.skip_rows.includes(row.row);
        const cb = el("input", { type: "checkbox", id: "skip-" + row.row });
        cb.checked = off;
        cb.addEventListener("change", () => toggleSkip(row.row, row.skipped, cb.checked));
        const li = el("li", { class: "row-item" + (off ? " row-off" : "") },
          el("div", { class: "row-head" },
            el("span", { class: "row-no" }, String(row.row)),
            row.skipped ? null : el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => seek(row.start), title: "跳到預覽的這裡" }, "▶ " + mmss(row.start)),
            el("label", { for: "skip-" + row.row, class: "small" }, cb, " 不要這一列"),
          ),
        );
        const tv = takeReviews[row.row];
        if (tv && !row.skipped) {
          const sel = el("select", { "aria-label": "第 " + row.row + " 列用哪一次" },
            ...tv.options.map((o) => el("option", { value: o.value }, o.label)));
          sel.value = currentChoice(tv);
          sel.addEventListener("change", () => setChoice(tv, sel.value));
          li.append(el("p", { class: "small" }, "用哪一次：", sel));
        }
        for (const s of row.subtitles) {
          const edited = (changes.subs[row.row] || {})[s.key];
          const input = el("input", { type: "text", "aria-label": "第 " + row.row + " 列的字幕", class: "sub-input" });
          input.value = edited !== undefined ? edited : s.text;
          input.addEventListener("input", () => setSub(row.row, s, input.value));
          li.append(input);
        }
        return li;
      }));
  }

  // ── 動畫圖卡（LK-10）：改字、換樣式、移到別句、拿掉；跟其他修改一起按「套用並重新產生預覽」 ──
  function cardValue(c) {
    const e = changes.cards[c.id] || {};
    return { style: e.style || c.style, lines: e.lines || c.lines, row: e.row || c.row, remove: Boolean(e.remove) };
  }

  function setCard(c, patch) {
    const cur = { ...(changes.cards[c.id] || {}), ...patch };
    if (cur.style === c.style) delete cur.style;
    if (cur.row === c.row) delete cur.row;
    if (!cur.style && cur.lines && JSON.stringify(cur.lines) === JSON.stringify(c.lines)) delete cur.lines;
    if (!cur.remove) delete cur.remove;
    if (Object.keys(cur).length) changes.cards[c.id] = cur; else delete changes.cards[c.id];
  }

  // 換樣式時把字搬過去：大標題 1 行、數字強調 2 行（小字可空白）、清單 2～4 點
  function linesFor(style, lines) {
    const filled = lines.filter((x) => x.trim());
    if (style === "title") return [filled[0] || ""];
    if (style === "number") return [lines[0] || "", lines[1] || ""];
    const out = filled.slice(0, 4);
    while (out.length < 2) out.push("");
    return out;
  }

  function renderCards() {
    const info = cut.cards || { cards: [] };
    const list = info.cards || [];
    $("cut-cards-box").hidden = list.length === 0 && !info.note;
    $("cut-cards-note").hidden = !info.note;
    $("cut-cards-note").textContent = info.note ? "⚠ " + info.note : "";
    const rows = cut.result.rows;
    const taken = new Map();
    for (const c of list) { const v = cardValue(c); if (!v.remove) taken.set(v.row, c.id); }
    $("cut-cards").replaceChildren(...list.map((c) => cardItem(c, info, rows, taken)));
  }

  function cardItem(c, info, rows, taken) {
    const v = cardValue(c);
    const moved = v.row !== c.row;
    const rowLine = (rows.find((x) => x.row === v.row) || {}).line || (moved ? "" : c.line);
    const where = moved ? el("span", { class: "muted small" }, "套用後移到這句")
      : c.start === null ? el("span", { class: "muted small" }, "這句沒剪進去，圖卡不會出現")
        : el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => seek(c.start), title: "跳到預覽的這裡" }, "▶ " + mmss(c.start));
    const toggle = el("button", { type: "button", class: "btn btn-text btn-small" }, v.remove ? "復原" : "拿掉");
    toggle.addEventListener("click", () => { setCard(c, { remove: !v.remove }); renderCut(); });
    const li = el("li", { class: "row-item card-item" + (v.remove ? " row-off" : "") },
      el("div", { class: "row-head" },
        el("span", { class: "row-no" }, String(v.row)),
        where,
        v.remove ? el("span", { class: "small" }, "套用後拿掉") : null,
        el("span", { class: "card-actions" }, toggle),
      ),
      rowLine ? el("p", { class: "small card-line" }, "「" + rowLine + "」") : null,
    );
    if (v.remove) return li;

    const id = "card-" + c.id;
    const style = el("select", { id: id + "-style" },
      ...Object.entries(info.styles).map(([k, name]) => el("option", { value: k }, name)));
    style.value = v.style;
    style.addEventListener("change", () => {
      setCard(c, { style: style.value, lines: linesFor(style.value, v.lines) });
      renderCut();
    });

    const fields = el("div", { class: "card-fields" },
      el("label", { for: id + "-style", class: "small" }, "樣式", style));
    const lines = [...v.lines];
    const chars = info.limits[v.style].chars;
    lines.forEach((text, k) => {
      const name = v.style === "title" ? "字" : v.style === "number" ? (k === 0 ? "大數字" : "小字（可以空白）") : "第 " + (k + 1) + " 點";
      const max = v.style === "number" && k === 0 ? info.big_chars : chars;
      const input = el("input", { type: "text", id: id + "-l" + k, maxlength: String(max) });
      input.value = text;
      input.addEventListener("input", () => {
        lines[k] = input.value;
        setCard(c, { lines: [...lines] });
        updateDirty();
      });
      fields.append(el("label", { for: id + "-l" + k, class: "small" }, name, input));
    });
    if (v.style === "list") {
      const lim = info.limits.list;
      const btns = el("div", { class: "card-actions" });
      if (lines.length < lim.max) {
        btns.append(el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => { setCard(c, { lines: [...lines, ""] }); renderCut(); } }, "＋ 加一點"));
      }
      if (lines.length > lim.min) {
        btns.append(el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => { setCard(c, { lines: lines.slice(0, -1) }); renderCut(); } }, "－ 拿掉最後一點"));
      }
      fields.append(btns);
    }

    const rowSel = el("select", { id: id + "-row" }, ...rows.map((x) => {
      const other = taken.has(x.row) && taken.get(x.row) !== c.id;
      const text = x.line.length > 14 ? x.line.slice(0, 14) + "…" : x.line;
      const o = el("option", { value: String(x.row) }, "第 " + x.row + " 列：" + text + (other ? "（已有圖卡）" : ""));
      if (other) o.disabled = true;
      return o;
    }));
    if (!rows.some((x) => x.row === v.row)) rowSel.prepend(el("option", { value: String(v.row) }, "第 " + v.row + " 列（沒剪進去）"));
    rowSel.value = String(v.row);
    rowSel.addEventListener("change", () => { setCard(c, { row: Number(rowSel.value) }); renderCut(); });
    fields.append(el("label", { for: id + "-row", class: "small" }, "放在哪一句", rowSel));
    li.append(fields);
    return li;
  }

  function clip(reviewId, k) {
    const file = "cut/review/" + reviewId.replace(/:/g, "_") + "_" + k + ".mp4";
    return el("video", { class: "review-clip", controls: "", preload: "metadata", src: mediaUrl(file) });
  }

  function isPause(v) {
    return v.kind === "pause" || v.kind === "pause-done";
  }

  function currentChoice(v) {
    if (isPause(v)) {
      const pid = v.id.slice("pause:".length);
      return changes.pauses[pid] || v.choice;
    }
    const pending = changes.takes[v.row];
    return pending !== undefined ? String(pending) : v.choice;
  }

  function setChoice(v, value) {
    if (isPause(v)) {
      const pid = v.id.slice("pause:".length);
      if (value === v.choice) delete changes.pauses[pid]; else changes.pauses[pid] = value;
    } else if (value === v.choice) {
      delete changes.takes[v.row];
    } else {
      changes.takes[v.row] = Number(value);
    }
    renderCut();
  }

  function toggleSkip(row, wasSkipped, off) {
    const list = wasSkipped ? changes.unskip_rows : changes.skip_rows;
    const want = wasSkipped ? !off : off;
    const i = list.indexOf(row);
    if (want && i < 0) list.push(row);
    if (!want && i >= 0) list.splice(i, 1);
    renderCut();
  }

  function setSub(row, s, text) {
    const m = changes.subs[row] || (changes.subs[row] = {});
    if (text.trim() === s.text) delete m[s.key]; else m[s.key] = text;
    if (!Object.keys(m).length) delete changes.subs[row];
    updateDirty();
  }

  function seek(t) {
    const v = $("cut-video");
    v.currentTime = t;
    v.play().catch(() => {});
  }

  // ── 對外 ──
  window.kuencutWork = {
    reloadFootage: () => loadFootage(),  // LK-09
    open(p) {
      project = p;
      footage = null;
      cut = null;
      changes = emptyChanges();
      clearTimeout(pollTimer);
      lockActions(false);
      for (const id of ["footage-job", "cut-job"]) $(id).hidden = true;
      $("cut-video").removeAttribute("src");
      delete $("cut-video").dataset.key;
      selectTab(tabForProject(p));
    },
    goTab,
    canLeave() {
      if (dirtyCount() && !confirm("剪輯頁還有修改沒套用，離開會丟掉。要離開嗎？")) return false;
      clearTimeout(pollTimer);
      $("cut-video").pause();
      return true;
    },
  };
})();
