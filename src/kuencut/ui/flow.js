"use strict";

// 專案頁的導引（LK-08）：步驟條的打勾、還不能做的頁面、右上角唯一一顆亮色的主按鈕。
// 共用 app.js 的 api、el、$、STEP_DEFS、nextStepIndex；work.js 的 kuencutWork.goTab。
//
// 主按鈕不自己做事：它「接手」這一頁原本的主要按鈕（照抄字、能不能按，按下去就是按那一顆，
// 那一顆先藏起來），或在這一頁已經做完時帶你去整體的下一步。
(() => {
  let project = null; // 目前打開的專案路徑
  let steps = null; // /api/progress 的結果；還沒拿到時是 null
  let refreshTimer = null;
  let syncQueued = false;
  let mirrored = null; // 目前被主按鈕接手的那一顆
  let mainAction = null;

  // ── 還不能做的頁：一句話＋一顆帶你去該做那一頁的按鈕 ──
  // need：要先到哪一頁才解得開（那一頁自己也被擋，就再往前一頁，不讓人跳兩次）
  const GATES = {
    "tab-cut": { panel: "panel-cut", need: "tab-footage", blocked: (s) => !s.has_footage && !s.cut, text: "剪輯要等素材放進來才能開始" },
    "tab-verify": { panel: "panel-verify", need: "tab-cut", blocked: (s) => !s.cut, text: "要先剪好一版，才能驗證" },
    "tab-versions": { panel: "panel-versions", need: "tab-cut", blocked: (s) => !s.cut, text: "要先剪好一版，才能做版本" },
  };
  function unlockTab(tab) {
    let need = GATES[tab].need;
    while (GATES[need] && GATES[need].blocked(steps)) need = GATES[need].need;
    return STEP_DEFS.find((d) => d.tab === need);
  }
  for (const g of Object.values(GATES)) {
    const go = el("button", { type: "button", class: "btn btn-primary gate-go" });
    go.addEventListener("click", () => { if (go.dataset.tab) $(go.dataset.tab).click(); });
    g.box = el("div", { class: "gate" }, el("p", { class: "empty-title" }, g.text), go);
    g.go = go;
    $(g.panel).prepend(g.box);
  }

  function currentTab() {
    return STEP_DEFS.find((d) => $(d.tab).getAttribute("aria-selected") === "true")?.tab;
  }

  const setText = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  const setAttr = (node, name, value) => {
    if (value === null) { if (node.hasAttribute(name)) node.removeAttribute(name); }
    else if (node.getAttribute(name) !== value) node.setAttribute(name, value);
  };

  // 第一個還沒做的步驟（帶路用）；全部做完回傳 null
  function firstTodo() {
    const i = nextStepIndex(steps);
    return i < 0 ? null : STEP_DEFS[i];
  }

  // 這一頁還沒做完時，接手哪一顆
  function pageButton(tab) {
    if (tab === "tab-script") return steps && steps.script ? null : $("btn-final");
    if (tab === "tab-footage") return steps && steps.footage ? null : $("btn-import");
    if (tab === "tab-cut") {
      if (!$("cut-apply-bar").hidden) return $("btn-cut-apply");
      return steps && steps.cut ? null : $("btn-cut");
    }
    if (tab === "tab-verify") return steps && steps.verify ? null : $("btn-verify");
    if (tab === "tab-versions") return $("versions-grid").hidden ? $("btn-versions") : "none";
    return null;
  }

  // 這一頁正在處理（Claude 在想、背景工作在跑）：帶路的主按鈕也停用，等它做完再走
  const BUSY = {
    "tab-script": () => $("sheet-fields").disabled,
    "tab-footage": () => $("btn-import").disabled,
    "tab-cut": () => $("btn-cut").disabled,
    "tab-verify": () => $("btn-verify").disabled,
  };

  function finalLabel(btn) {
    const fs = $("final-status");
    const m = fs.textContent.match(/第 (\d+) 版/);
    if (btn.textContent.trim() === "定稿" && !fs.hidden && fs.classList.contains("final-changed") && m) {
      return "定稿（第 " + (Number(m[1]) + 1) + " 版）";
    }
    return btn.textContent;
  }

  function sync() {
    syncQueued = false;
    if (!project || $("view-project").hidden) return;
    const tab = currentTab();
    const next = steps ? nextStepIndex(steps) : null;

    // 步驟條：綠勾＝做完、青色＝下一步（第一個還沒打勾的）
    STEP_DEFS.forEach((d, i) => {
      const t = $(d.tab);
      const done = Boolean(steps && steps[d.key]);
      const isNext = steps !== null && i === next;
      t.classList.toggle("done", done);
      t.classList.toggle("next", isNext);
      setText(t.querySelector(".n"), done ? "✓" : String(i + 1));
      const name = t.textContent.replace(/^[✓\d]+/, "");
      setAttr(t, "aria-label", name + (done ? "（已完成）" : isNext ? "（下一步）" : ""));
    });

    // 還不能做的頁
    let gated = false;
    for (const [gTab, g] of Object.entries(GATES)) {
      const on = Boolean(steps && gTab === tab && g.blocked(steps));
      $(g.panel).classList.toggle("gated", on);
      if (on) {
        gated = true;
        const to = unlockTab(gTab);
        setText(g.go, to.go);
        setAttr(g.go, "data-tab", to.tab);
      }
    }

    // 主按鈕
    let src = gated ? "none" : pageButton(tab);
    let label = "";
    let action = null;
    let disabled = false;
    if (src === null) {
      const todo = firstTodo();
      if (todo && todo.tab !== tab) {
        label = todo.go + " →";
        action = () => $(todo.tab).click();
        disabled = Boolean(BUSY[tab] && BUSY[tab]());
      }
      src = "none";
    } else if (src !== "none" && src.hidden) {
      src = "none"; // 這一頁原本就沒有可以按的（例：載入中、驗證還沒準備好）
    }
    if (src !== "none") {
      label = src.id === "btn-final" ? finalLabel(src) : src.textContent;
      disabled = src.disabled;
      action = () => src.click();
    }
    if (mirrored && mirrored !== src) mirrored.classList.remove("is-mirrored");
    mirrored = src !== "none" ? src : null;
    if (mirrored) mirrored.classList.add("is-mirrored");

    const main = $("btn-main");
    main.classList.toggle("gone", !action);
    setText(main, label);
    if (main.disabled !== disabled) main.disabled = disabled;
    mainAction = action;
  }

  function queueSync() {
    if (syncQueued) return;
    syncQueued = true;
    setTimeout(sync, 16); // 不用 requestAnimationFrame：視窗被縮小時它會停，背景工作做完主按鈕就不會跟著變
  }

  $("btn-main").addEventListener("click", () => { if (mainAction) mainAction(); });

  async function refresh() {
    clearTimeout(refreshTimer);
    const path = project;
    if (!path) return;
    try {
      const data = await origApi("/api/progress?path=" + encodeURIComponent(path));
      if (project !== path) return;
      steps = data.steps;
      queueSync();
    } catch { /* 步驟條只是顯示，拿不到不影響操作 */ }
  }
  function scheduleRefresh() {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, 400);
  }

  // 做了會改變進度的事（存腳本、定稿、匯入、剪輯、驗證、產生或輸出版本），或背景工作做完，就重算打勾
  const origApi = window.api;
  window.api = async function (path, body) {
    const data = await origApi(path, body);
    if (project) {
      // 打字自動存檔很密，等一下再一起算；按了按鈕的（定稿、匯入、剪輯…）馬上算，主按鈕才不會停在舊的字
      if (body !== undefined && path === "/api/script/rows") scheduleRefresh();
      else if (body !== undefined && /^\/api\/(script|footage|cut|verify|versions|resolve)\//.test(path)) refresh();
      else if (path.startsWith("/api/job?") && data.job && data.job.state !== "running") scheduleRefresh();
    }
    return data;
  };

  // 頁面上任何按鈕的字、能不能按、看不看得到變了，主按鈕跟著變
  new MutationObserver(queueSync).observe($("view-project"), {
    subtree: true, childList: true, characterData: true, attributes: true,
    attributeFilter: ["hidden", "disabled", "class", "aria-selected"],
  });

  document.addEventListener("kuencut:project-opened", (e) => {
    project = e.detail.path;
    steps = e.detail.steps || null;
    queueSync();
    refresh();
  });
  document.addEventListener("kuencut:project-closed", () => {
    project = null;
    steps = null;
    clearTimeout(refreshTimer);
    if (mirrored) mirrored.classList.remove("is-mirrored");
    mirrored = null;
  });

  window.kuencutFlow = { refresh };
})();
