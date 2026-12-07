"use strict";

// 「素材」分頁的找免費素材（LK-09）。work.js 每次畫完素材頁發 kuencut:footage-rendered，這裡接著在還缺畫面的列加上
// 「上網找」、候選與預覽。共用 app.js 的 api、el、$、showError。
(() => {
  const KIND = { video: "影片", photo: "照片" };
  const PROVIDERS = ["pixabay", "coverr"]; // 跟 stock.py 的 PROVIDERS 同一份
  let project = null;
  let footage = null; // 最近一次畫的素材頁資料
  let stock = null; // /api/stock 的結果
  let open = new Set(); // 展開候選的列
  let busy = false;
  let timer = null;
  let afterKeys = null; // 填完金鑰要接著做的事
  let previewing = null; // { row, cand }
  const rowErrors = {}; // 這次操作的白話錯誤（依列）

  const mmss = (s) => Math.floor(s / 60) + ":" + String(Math.round(s % 60)).padStart(2, "0");
  const anyKey = () => stock && Object.values(stock.keys).some((k) => k.set);
  // 跟後端 stock.missing_rows 同一個條件：B-roll／照片列、還沒有放素材
  const needsVisual = (r) => (r.shot_type === "broll" || r.shot_type === "photo") && r.assigned.length === 0;
  const stockItem = (r) => footage.items.find((i) => r.assigned.includes(i.id) && i.stock);

  async function loadStock() {
    if (!project) return;
    try {
      stock = await api("/api/stock?path=" + encodeURIComponent(project.path));
    } catch (err) {
      showError("footage-error", err.message);
      return;
    }
    render();
    if (stock.job && stock.job.state === "running" && !busy) watch(stock.job, null);
  }

  // ── 背景工作（找候選、下載） ──
  function lockButtons() {
    document.querySelectorAll(".stock-act").forEach((b) => { b.disabled = busy; });
  }
  function setBusy(on) {
    busy = on;
    lockButtons();
    $("btn-import").disabled = on;  // 下載素材時不能同時匯入（同一份素材清單）
  }

  function showJob(job) {
    $("footage-job").hidden = !job || job.state !== "running";
    if (!job) return;
    $("footage-job-label").textContent = job.label;
    $("footage-job-pct").textContent = Math.round(job.progress * 100) + "%";
    $("footage-job-bar").value = job.progress;
  }

  function watch(job, rows) {
    clearTimeout(timer);
    setBusy(true);
    showJob(job);
    const forProject = project;
    const tick = async () => {
      if (project !== forProject) return;
      let j;
      try {
        j = (await api("/api/job?id=" + job.id)).job;
      } catch (err) {
        setBusy(false);
        showError("footage-error", err.message);
        return;
      }
      showJob(j);
      if (j.state === "running") { timer = setTimeout(tick, 500); return; }
      setBusy(false);
      await done(j, rows);
    };
    timer = setTimeout(tick, 400);
  }

  async function done(job, rows) {
    if (job.kind === "stock-pick") {
      if (job.state === "error") {
        if (rows) rowErrors[rows[0]] = job.error;
        else showError("footage-error", job.error);
      } else if (rows) {
        open.delete(rows[0]);
      }
      if (window.kuencutWork) await window.kuencutWork.reloadFootage();  // 重畫後會再接回這裡
      if (window.kuencutFlow) window.kuencutFlow.refresh();
      return;
    }
    if (job.state === "error") {
      if (rows && rows.length === 1) rowErrors[rows[0]] = job.error;
      else showError("footage-error", job.error);
    } else {
      const found = Object.keys((job.result && job.result.rows) || {}).map(Number);
      found.forEach((r) => { open.add(r); delete rowErrors[r]; });
    }
    await loadStock();
  }

  async function start(path, body, rows) {
    if (busy) return;
    if (rows) rows.forEach((r) => delete rowErrors[r]);
    showError("footage-error", "");
    try {
      const { job } = await api(path, { path: project.path, ...body });
      watch(job, rows);
    } catch (err) {
      if (rows && rows.length === 1) { rowErrors[rows[0]] = err.message; render(); }
      else showError("footage-error", err.message);
    }
  }

  function find(rows, extra = {}) {
    if (!anyKey()) { openKeys(() => find(rows, extra)); return; }
    start("/api/stock/find", { rows, ...extra }, rows || null);
  }

  function pick(row, cand) {
    start("/api/stock/pick", { row, candidate: cand.id }, [row]);
  }

  // ── 畫面 ──
  // Coverr 免費金鑰的規定：顯示它的影片要標「Video by 作者 on Coverr」，作者與 Coverr 都要能點
  function coverrCredit(c) {
    const link = (href, text) => el("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
    const who = c.author ? (c.author_url ? link(c.author_url, c.author) : c.author) : null;
    return who ? ["Video by ", who, " on ", link("https://coverr.co", "Coverr")] : ["Video on ", link("https://coverr.co", "Coverr")];
  }

  function candCard(row, c, inUse) {
    const thumb = el("button", { type: "button", class: "stock-thumb", "aria-label": "預覽 " + KIND[c.kind] + "（" + c.provider_label + "）",
      onclick: () => openPreview(row, c) },
    el("img", { src: c.thumb, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }),
    el("span", { class: "stock-kind" }, c.kind === "video" ? "▶ " + mmss(c.duration) : "照片"));
    return el("li", { class: "stock-card" },
      thumb,
      el("p", { class: "small muted stock-meta" }, ...(c.provider === "coverr" ? coverrCredit(c) : [c.provider_label]),
        c.portrait ? "" : "・橫的"),
      inUse
        ? el("button", { type: "button", class: "btn btn-secondary btn-small", disabled: "" }, "用中")
        : el("button", { type: "button", class: "btn btn-secondary btn-small stock-act", onclick: () => pick(row, c) }, "用這個"),
    );
  }

  function rowBox(r) {
    const entry = stock.rows[String(r.row)];
    const has = stockItem(r);
    const box = el("div", { class: "stock-box" });
    const isOpen = open.has(r.row) && entry;
    if (!isOpen) {
      if (has) {
        box.append(el("button", { type: "button", class: "btn btn-text btn-small stock-act",
          onclick: () => { if (entry) { open.add(r.row); render(); } else find([r.row]); } }, "換一個"));
      } else {
        box.append(el("button", { type: "button", class: "btn btn-secondary btn-small stock-act",
          onclick: () => { if (entry && entry.candidates.length) { open.add(r.row); render(); } else find([r.row]); } },
        "上網找"));
      }
    } else {
      const input = el("input", { type: "text", value: entry.query, "aria-label": "第 " + r.row + " 列的搜尋字（英文）",
        spellcheck: "false", maxlength: "80" });
      const research = el("button", { type: "button", class: "btn btn-secondary btn-small stock-act" }, "用這組字找");
      research.addEventListener("click", () => find([r.row], { query: input.value }));
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); research.click(); } });
      box.append(
        el("div", { class: "stock-query" },
          el("span", { class: "small muted" }, "搜尋字"),
          input, research,
          el("button", { type: "button", class: "btn btn-text btn-small stock-act",
            onclick: () => find([r.row], { query: entry.query, more: true }) }, "再找一批"),
          el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => { open.delete(r.row); render(); } }, "收起"),
        ),
      );
      for (const n of entry.notes || []) box.append(el("p", { class: "small status-warn" }, "⚠ " + n));
      if (entry.error) box.append(el("p", { class: "alert" }, "✕ " + entry.error));
      if (entry.candidates.length) {
        if (entry.error) box.append(el("p", { class: "muted small" }, "上一次找到的："));
        const used = has && has.stock ? has.stock.candidate : "";
        box.append(el("ul", { class: "stock-grid" }, ...entry.candidates.map((c) => candCard(r.row, c, c.id === used))));
      } else if (!entry.error) {
        box.append(el("p", { class: "muted small" }, "這組字找不到，換幾個英文字再找一次"));
      }
    }
    if (rowErrors[r.row]) box.append(el("p", { class: "alert" }, "✕ " + rowErrors[r.row]));
    return box;
  }

  function render() {
    if (!footage || !stock || !footage.has_sheet) return;
    const want = footage.rows.filter(needsVisual);
    // 還缺這些 → 一次找完
    let bar = $("stock-bar");
    if (!bar) {
      bar = el("div", { id: "stock-bar", class: "stock-bar" });
      $("footage-missing").append(bar);
    }
    bar.replaceChildren(
      want.length ? el("button", { type: "button", class: "btn btn-secondary btn-small stock-act",
        onclick: () => find(null) }, "幫還缺畫面的列都找候選") : "",
      el("button", { type: "button", class: "btn btn-text btn-small", onclick: () => openKeys(null) },
        anyKey() ? "素材站金鑰" : "素材站金鑰（還沒填）"),
    );
    for (const r of footage.rows) {
      const li = document.querySelector('#footage-rows li[data-row="' + r.row + '"]');
      if (!li) continue;
      li.querySelector(".stock-box")?.remove();
      if (needsVisual(r) || stockItem(r)) li.append(rowBox(r));
    }
    lockButtons();
  }

  // ── 預覽 ──
  function openPreview(row, c) {
    previewing = { row, cand: c };
    const media = c.kind === "video"
      ? el("video", { src: c.preview, controls: "", autoplay: "", muted: "", loop: "", playsinline: "" })
      : el("img", { src: c.preview, alt: "" });
    if (c.kind === "video") media.muted = true;
    media.addEventListener("error", () => showError("stock-preview-error", "預覽載入不了，請確認電腦有連上網路"));
    $("stock-preview-media").replaceChildren(media);
    showError("stock-preview-error", "");
    $("dlg-stock-preview-title").textContent = "第 " + row + " 列・" + KIND[c.kind] + (c.kind === "video" ? " " + mmss(c.duration) : "");
    $("stock-preview-credit").replaceChildren(...(c.provider === "coverr" ? [...coverrCredit(c), "　"] : [c.author ? "作者：" + c.author + "　" : ""]),
      c.page_url ? el("a", { href: c.page_url, target: "_blank", rel: "noopener noreferrer" }, "在 " + c.provider_label + " 看原頁") : c.provider_label,
    );
    const cur = footage.items.find((i) => i.stock && i.row === row);
    const inUse = Boolean(cur && cur.stock.candidate === c.id);
    $("btn-stock-use").disabled = busy || inUse;
    $("btn-stock-use").textContent = inUse ? "用中" : "用這個";
    $("dlg-stock-preview").showModal();
  }
  $("dlg-stock-preview").addEventListener("close", () => {
    const v = $("stock-preview-media").querySelector("video");
    if (v) v.pause();
    $("stock-preview-media").replaceChildren();
  });
  $("btn-stock-use").addEventListener("click", () => {
    const p = previewing;
    $("dlg-stock-preview").close();
    if (p) pick(p.row, p.cand);
  });

  // ── 金鑰 ──
  function openKeys(then) {
    afterKeys = then;
    $("form-stock-keys").reset();
    showError("stock-keys-error", "");
    for (const p of PROVIDERS) {
      const k = stock ? stock.keys[p] : { set: false };
      $("stock-key-" + p).placeholder = k.set ? "已填（結尾 " + k.hint + "），要換就貼新的" : "";
      $("btn-clear-" + p).hidden = !k.set;
    }
    $("btn-save-keys").disabled = true;
    $("dlg-stock-keys").showModal();
    $("stock-key-" + PROVIDERS[0]).focus();
  }
  const typed = () => PROVIDERS.filter((p) => $("stock-key-" + p).value.trim());
  for (const p of PROVIDERS) {
    $("stock-key-" + p).addEventListener("input", () => { $("btn-save-keys").disabled = typed().length === 0; });
    $("btn-clear-" + p).addEventListener("click", () => saveKeys({ [p]: "" }, false));
  }
  async function saveKeys(keys, close) {
    showError("stock-keys-error", "");
    try {
      const res = await api("/api/stock/keys", { keys });
      if (stock) stock.keys = res.keys;
    } catch (err) {
      showError("stock-keys-error", err.message);
      return;
    }
    if (close) {
      $("dlg-stock-keys").close();
      const then = afterKeys;
      afterKeys = null;
      render();
      if (then && anyKey()) then();
    } else {
      openKeys(afterKeys);
      render();
    }
  }
  $("form-stock-keys").addEventListener("submit", (e) => {
    e.preventDefault();
    const keys = Object.fromEntries(typed().map((p) => [p, $("stock-key-" + p).value.trim()]));
    if (Object.keys(keys).length) saveKeys(keys, true);
  });

  // ── 接上專案與素材頁 ──
  document.addEventListener("kuencut:project-opened", (e) => {
    clearTimeout(timer);
    project = e.detail;
    stock = null;
    footage = null;
    open = new Set();
    busy = false;
    Object.keys(rowErrors).forEach((k) => delete rowErrors[k]);
  });
  document.addEventListener("kuencut:project-closed", () => { clearTimeout(timer); project = null; });
  document.addEventListener("kuencut:footage-rendered", (e) => {
    footage = e.detail;
    if (!project) return;
    if (stock) render();
    loadStock();
  });
})();
