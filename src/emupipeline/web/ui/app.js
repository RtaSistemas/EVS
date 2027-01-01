/* ============================================================
   EmuPipeline Control Center — app.js
   No framework. It uses /api/* and gets the progress by SSE.
   ============================================================ */
"use strict";

const $ = (sel) => document.querySelector(sel);

const state = {
  steps: [],            // metadata from /api/steps
  sequence: [],         // IDs of the selected steps, in the sequence of the run
  job: null,            // the last known run
  running: false,
  lastSeq: 0,
  instance: "",          // ID of the server process (it changes when the server starts again)
  source: null,         // EventSource
  logLines: 0,
  logJob: null,         // the run of the lines in the log (a new run clears the log)
  logDir: "",           // paths.output_logs, to tell where the full log is
  timer: null,
};

const MAX_LOG_LINES = 3000;
const LEVELS = { DEBUG: 10, INFO: 20, WARNING: 30, ERROR: 40, CRITICAL: 50 };
const STATE_ICON = { pending: "○", running: "►", done: "✓", error: "✗", skipped: "–", cancelled: "■" };
const STATE_TEXT = { pending: "waiting", running: "running", done: "completed", error: "error",
                     skipped: "skipped", cancelled: "cancelled" };
const JOB_BADGE = {
  queued:    ["badge-run",   "In the queue"],
  running:   ["badge-run",   "Running"],
  done:      ["badge-ok",    "Completed"],
  failed:    ["badge-error", "With errors"],
  cancelled: ["badge-warn",  "Cancelled"],
};
const MODE_INFO = {
  "dry-run": { button: "▶ Simulate", help: "Simulation: the steps only write to the log what they would do. No file changes." },
  "audit":   { button: "▶ Audit",    help: "Audit: no file changes. At the end, audit_report.html shows each planned action." },
  "normal":  { button: "▶ Run",      help: "Real run: files change. Do a simulation or an audit first." },
};
const STORE_KEY = "emupipeline.cc.v1";

/* ── utilities ──────────────────────────────────────────────────── */

/** Drawing of icons/<name>.svg in the color of the text; the caller gives a text or an aria-label. */
function icon(name) {
  return el("span", { class: `ico ico-${name}`, "aria-hidden": "true" });
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    // CSP without 'unsafe-inline': styles only by CSSOM, never by the style attribute (T15).
    else if (k === "style") {
      for (const decl of String(v).split(";")) {
        const i = decl.indexOf(":");
        if (i > 0) node.style.setProperty(decl.slice(0, i).trim(), decl.slice(i + 1).trim());
      }
    }
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
    opts.headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch { /* answer without JSON */ }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    if (!detail && data && Array.isArray(data.errors)) {
      detail = data.errors.map((e) => `${e.field}: ${e.message}`).join("; ");
    }
    throw Object.assign(new Error(detail || `Error ${res.status}`), { status: res.status });
  }
  return data;
}

// Dialogs by keyboard: each one remembers what opened it and gives the focus back when it closes.
const dialogOpeners = new Map();
function rememberOpener(overlay) {
  if (!dialogOpeners.has(overlay)) dialogOpeners.set(overlay, document.activeElement);
}
function restoreFocus(overlay) {
  const opener = dialogOpeners.get(overlay);
  dialogOpeners.delete(overlay);
  if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
}

// Open dialogs, from the top one to the bottom one (the same sequence as Esc).
const DIALOG_ORDER = ["picker", "settings", "fav", "favdel", "confirm", "missing", "tools", "cmd", "tri"];
const FOCUSABLE_IN_DIALOG = "a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])";

function topDialog() {
  for (const name of DIALOG_ORDER) {
    const overlay = document.getElementById(`${name}-overlay`);
    if (overlay && !overlay.classList.contains("hidden")) return overlay.querySelector(".modal");
  }
  return null;
}

/* Tab and Shift+Tab stay in the top dialog (the background does not get the focus). */
function trapTab(e) {
  const modal = topDialog();
  if (!modal) return;
  const items = [...modal.querySelectorAll(FOCUSABLE_IN_DIALOG)]
    .filter((n) => !n.disabled && n.getClientRects().length > 0);
  if (!items.length) { e.preventDefault(); return; }
  const first = items[0];
  const last = items[items.length - 1];
  const inside = modal.contains(document.activeElement);
  if (!inside) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
  else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

let toastTimer = null;
function toast(message, isError = false) {
  const t = $("#toast");
  $("#toast-text").textContent = message;
  t.classList.toggle("error", isError);
  t.classList.remove("hidden");
  $("#btn-toast-close").classList.toggle("hidden", !isError);
  announce(message, isError);
  clearTimeout(toastTimer);
  // An error stays until it is closed; a message stays for the time to read it (15 letters each second).
  if (!isError) toastTimer = setTimeout(hideToast, Math.max(4000, message.length * 67));
}

function hideToast() {
  $("#toast").classList.add("hidden");
}

/* Speaks to the screen reader (the region exists from the start: if not, the change is not read). */
function announce(message, isError = false) {
  const box = $(isError ? "#announce-error" : "#announce");
  box.textContent = "";
  setTimeout(() => { box.textContent = message; }, 50);
}

function fmtTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
}

function fmtDuration(seconds) {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return m < 60 ? `${m}m${String(s).padStart(2, "0")}s` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}m`;
}

/** Cuts the start of a long path and keeps the end, which is the important part. */
function shortPath(path, max = 46) {
  if (!path) return "—";
  return path.length > max ? `…${path.slice(-(max - 1))}` : path;
}

function fmtSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

/** "approximately 4 min to go" from seconds (null = there is no estimate yet). */
function fmtEta(seconds) {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < 60) return "less than 1 min to go";
  const m = Math.round(seconds / 60);
  return m < 60 ? `approximately ${m} min to go` : `approximately ${Math.floor(m / 60)} h ${m % 60} min to go`;
}

// Statistics in bytes (they show in the line of the disk space, not as a count).
const SIZE_KEYS = new Set(["bytes_before", "bytes_after"]);

/** Chips "optimized 110 · skipped — already in H.265 1951". */
function statChips(counts, labels) {
  return Object.entries(counts || {})
    .filter(([k]) => !SIZE_KEYS.has(k))
    .sort(([a], [b]) => (a === "error") - (b === "error") || a.localeCompare(b))
    .map(([k, v]) => {
      const kind = k === "error" && v ? " bad" : (k === "skipped" || k.startsWith("skipped_")) ? " dim" : "";
      return el("span", { class: `stat-chip${kind}`, title: k }, `${(labels && labels[k]) || k} `, el("b", { text: v }));
    });
}

function loadPrefs() {
  try { return JSON.parse(localStorage.getItem(STORE_KEY)) || {}; } catch { return {}; }
}

function savePrefs() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({
      sequence: selectedSteps(),
      favorite: favState.current,
      mode: currentMode(),
      threads: $("#opt-threads").value,
      errors: $("#opt-errors").value,
    }));
  } catch { /* no local storage */ }
}

/* ── configuration and folders ───────────────────────────────────── */

async function loadInfo() {
  const info = await api("/api/info");
  $("#app-version").textContent = `v${info.version}`;
  const alert = $("#config-alert");
  alert.classList.toggle("alert-missing", info.configured === false);
  if (info.config_error) {
    alert.textContent = info.configured === false
      ? "Nothing is configured yet: fill in the Settings (at a minimum, the folders) and save."
      : `Problem in the configuration: ${info.config_error}`;
    alert.classList.remove("hidden");
  } else {
    alert.classList.add("hidden");
  }
  const cfgPath = $("#config-path");
  cfgPath.textContent = shortPath(info.config_origin, 40);
  cfgPath.title = info.config_origin || "";
  const base = $("#base-dir");
  base.textContent = shortPath(info.base_dir, 40);
  base.title = info.base_dir || "";
  $("#opt-threads").placeholder = info.threads ? `config: ${info.threads}` : "config";

  state.logDir = (info.paths.find((p) => p.key === "output_logs") || {}).path || "";

  const list = $("#path-list");
  list.replaceChildren();
  if (!info.paths.length) {
    list.append(el("li", { class: "muted", text: "There is no configuration." }));
    return info;
  }
  const statusText = { ok: "it exists", missing: "it does not exist", pending: "EmuPipeline will make it", unset: "not configured" };
  for (const p of info.paths) {
    const row = el("li", { class: "path-row", title: `${p.path || "—"} (${statusText[p.status]})` },
      el("span", { class: `dot dot-${p.status}`, role: "img", "aria-label": statusText[p.status] }),
      el("span", { class: "path-text" },
        el("span", { class: "path-label", text: p.label }),
        el("span", { class: "path-value", text: p.path ? shortPath(p.path) : "not configured" })),
      p.status === "ok" || p.status === "pending"
        ? el("button", { class: "btn-chip", type: "button", title: "Open the folder",
                         "aria-label": `Open the folder ${p.label}`, onclick: () => openFolder(p.key) }, icon("folder"))
        : el("span"));
    list.append(row);
  }
  return info;
}

async function openFolder(key) {
  try {
    const r = await api("/api/open-folder", { method: "POST", body: { key } });
    if (!r.opened) toast(r.detail || "Cannot open the folder.", true);
  } catch (e) { toast(e.message, true); }
}

/* ── steps ──────────────────────────────────────────────────────── */

/* An automatic step that has the folder and the program that it needs. */
function stepReady(s) {
  return s.in_pipeline && !s.missing_paths.length && !s.missing_tools.length;
}

/* Selects the ready steps and tells which ones are not selected, and why. */
function selectReady() {
  setSelection(state.steps.filter(stepReady).map((s) => s.id));
  const left = state.steps.filter((s) => s.in_pipeline && !stepReady(s));
  if (left.length) {
    toast(`Not selected: ${left.map((s) => `${s.label} (missing: ${
      [...s.missing_paths, ...s.missing_tools].map((m) => m.label).join(", ")})`).join("; ")}.`);
  }
}

async function loadSteps() {
  const data = await api("/api/steps");
  state.steps = data.steps;
  const prefs = loadPrefs();
  // `selected`: what an older version saved, without the sequence.
  state.sequence = prefs.sequence ? prefs.sequence.filter(stepById)
    : byPlace(prefs.selected || state.steps.filter(stepReady).map((s) => s.id));
  const selected = new Set(state.sequence);

  // Groups and steps in the recommended sequence, as the server sent them.
  const groups = new Map();
  for (const s of state.steps) {
    if (!groups.has(s.group)) groups.set(s.group, []);
    groups.get(s.group).push(s);
  }
  const box = $("#step-list");
  box.replaceChildren();
  for (const [name, items] of groups) {
    const g = el("div", { class: "step-group" }, el("h3", { class: "step-group-title", text: name }));
    for (const s of items) {
      const tags = [];
      if (!s.in_pipeline) tags.push(el("span", { class: "tag", title: "Not in the --pipeline of the terminal: you decide when to run it", text: "manual" }));
      if (s.warnings.length) tags.push(el("span", { class: "tag", title: s.warnings.join("\n"), text: "changes files" }));
      for (const m of s.missing_paths) {
        tags.push(el("span", { class: "tag tag-missing", title: `${m.key} is not configured or does not exist`, text: `missing: ${m.label}` }));
      }
      for (const t of s.missing_tools || []) {
        tags.push(el("span", { class: "tag tag-missing", title: `Cannot find ${t.label}`, text: `missing: ${t.id}` }));
      }
      const input = el("input", { type: "checkbox", value: s.id, checked: selected.has(s.id),
                                  onchange: (e) => toggleStep(s.id, e.target.checked) });
      g.append(el("label", { class: "step-item", title: s.description },
        input,
        el("span", { class: "step-body" },
          el("span", { class: "step-label", text: s.label }),
          tags.length ? el("span", { class: "step-tags" }, tags) : null)));
    }
    box.append(g);
  }
  renderSequence();
  refreshRunButton();
}

function selectedSteps() {
  return [...state.sequence];
}

function setSelection(ids) {
  setSequence(byPlace(ids));
}

function currentMode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

function refreshRunButton() {
  const btn = $("#btn-run");
  const mode = currentMode();
  $("#mode-help").textContent = MODE_INFO[mode].help;
  btn.classList.toggle("danger", mode === "normal");
  btn.classList.toggle("running", state.running);
  if (state.running) {
    btn.textContent = "Running…";
    btn.disabled = true;
    btn.title = "";
  } else {
    const n = selectedSteps().length;
    // An installation or a command is running: the server would refuse (409); wait for the end.
    const busy = toolsState.busy ? "Wait until the installation of tools stops."
      : cmdState.running || cmdState.starting ? "Wait until the current command stops." : "";
    btn.textContent = n ? `${MODE_INFO[mode].button} (${n})` : MODE_INFO[mode].button;
    btn.disabled = n === 0 || busy !== "";
    btn.title = busy;
  }
  $("#btn-cancel").classList.toggle("hidden", !state.running);
  for (const i of document.querySelectorAll("#step-list input, input[name=mode], #opt-threads, #opt-errors, #btn-reload, #btn-preset-pipeline, #btn-preset-none")) {
    i.disabled = state.running;
  }
  $("#btn-seq-reset").disabled = state.running;
}

/* ── run ────────────────────────────────────────────────────────── */

function buildPayload() {
  const threads = parseInt($("#opt-threads").value, 10);
  return {
    steps: selectedSteps(),
    keep_order: true,
    mode: currentMode(),
    stop_on_error: $("#opt-errors").value === "stop",
    threads: Number.isFinite(threads) ? threads : null,
    reverify: $("#opt-reverify").checked,
  };
}

async function onRunClick() {
  if (state.preparing) return;  // double click: one request only
  const payload = buildPayload();
  if (!payload.steps.length) return;
  state.preparing = true;
  try {
    // The warnings ("changes files") and the missing tools come from the configuration of NOW:
    // it can change after the page opens (Settings, a different tab, the terminal).
    await loadSteps();
  } catch (e) {
    toast(`Cannot check the steps: ${e.message}`, true);
    return;
  } finally {
    state.preparing = false;
  }
  const missing = state.steps.filter((s) => payload.steps.includes(s.id) && (s.missing_tools || []).length);
  if (missing.length) {
    openMissing(payload, missing);
    return;
  }
  proceedRun(payload);
}

function proceedRun(payload) {
  if (payload.mode === "normal") {
    openConfirm(payload);
  } else {
    startRun(payload);
  }
}

function openConfirm(payload) {
  const list = $("#confirm-list");
  list.replaceChildren();
  const chosen = payload.steps.map(stepById).filter(Boolean);
  const risky = chosen.filter((s) => s.warnings.length);
  if (!risky.length) {
    list.append(el("li", {}, "The selected steps write the result to the output folders. The input files do not change."));
  }
  for (const s of risky) {
    for (const w of s.warnings) {
      list.append(el("li", { class: "danger" }, el("b", { text: `${s.label}: ` }), w));
    }
  }
  for (const text of orderWarnings(payload.steps.filter(stepById))) {
    list.append(el("li", {}, el("b", { text: "Sequence: " }), text));
  }
  const ok = $("#btn-confirm-ok");
  ok.onclick = () => {
    closeConfirm();
    startRun(payload);
  };
  $("#confirm-overlay").classList.remove("hidden");
  $("#btn-confirm-cancel").focus();
}

function closeConfirm() {
  $("#confirm-overlay").classList.add("hidden");
  $("#btn-run").focus();
}

async function startRun(payload) {
  try {
    // The log is not cleared here: a refusal (409) would delete the log of the last run.
    // The first line of the new run clears the log (appendLog).
    const r = await api("/api/run", { method: "POST", body: payload });
    savePrefs();
    // A short job can stop before this answer arrives. If the SSE showed
    // this job already, its state is newer than the state in the answer.
    if (!state.job || state.job.id !== r.job.id) applyJob(r.job);
  } catch (e) {
    toast(e.message, true);
  }
}

async function cancelRun() {
  try {
    const r = await api("/api/cancel", { method: "POST" });
    if (r.cancelled) toast("Cancel requested. The files in progress will be completed; no other file starts.");
  } catch (e) { toast(e.message, true); }
}

/* ── progress ───────────────────────────────────────────────────── */

function applyJob(job) {
  const wasRunning = state.running;
  state.job = job;
  state.running = job && (job.status === "running" || job.status === "queued");
  renderJob();
  refreshRunButton();
  if (wasRunning !== state.running && state.steps.length) renderSequence();
  if (wasRunning && !state.running && job) {
    const msg = { done: "The run is completed.", failed: "The run stopped with an error.", cancelled: "The run was cancelled." }[job.status];
    if (msg) toast(msg, job.status === "failed");
    loadReports();
    loadOriginals();
    loadTriage();
    refreshAfterRun();
  }
}

/** The run made folders: the dots and the "missing: …" change; the selection and the focus stay. */
async function refreshAfterRun() {
  savePrefs();
  const active = document.activeElement;
  const focused = active && active.closest("#step-list") ? active.value : null;
  try {
    await Promise.all([loadInfo(), loadSteps()]);
  } catch (e) { toast(e.message, true); }
  if (focused) $(`#step-list input[value="${focused}"]`)?.focus();
  loadPreviewLists();  // the format and the name of the pictures can be different now
}

function applyStep(step) {
  if (!state.job) return;
  const i = state.job.steps.findIndex((s) => s.id === step.id);
  if (i >= 0) state.job.steps[i] = step;
  renderJob();
}

function renderJob() {
  const job = state.job;
  const badge = $("#job-badge");
  if (!job) {
    badge.className = "badge badge-dim";
    badge.textContent = "No run";
    $("#nav-run-state").textContent = "";
    $("#idle-msg").classList.remove("hidden");
    $("#job-view").classList.add("hidden");
    return;
  }
  $("#idle-msg").classList.add("hidden");
  $("#job-view").classList.remove("hidden");
  const [cls, text] = JOB_BADGE[job.status] || ["badge-dim", job.status];
  const modeLabel = { "dry-run": "simulation", audit: "audit", normal: "real run" }[job.mode] || job.mode;
  badge.className = `badge ${cls}`;
  badge.textContent = `${text} · ${modeLabel}`;

  const total = job.steps.length;
  const finished = job.steps.filter((s) => !["pending", "running"].includes(s.state)).length;
  const current = job.steps.find((s) => s.state === "running");
  const cp = current && current.progress;
  // In the current step, the bar moves with each file.
  const frac = cp && cp.total ? cp.done / cp.total : 0;
  const percent = total ? Math.round(((finished + frac) / total) * 100) : 0;
  $("#progress-fill").style.width = `${percent}%`;
  $("#progress-bar").setAttribute("aria-valuenow", percent);
  $("#nav-run-state").textContent = state.running ? `${percent}%` : "";
  // Each step that starts is announced; the files are not (there can be thousands).
  const speaking = current ? `${job.id}:${current.id}` : "";
  if (current && state.spoken !== speaking) announce(`Step ${finished + 1} of ${total}: ${current.label}`);
  state.spoken = speaking;
  let ptext = `${finished}/${total} steps`;
  if (current) {
    ptext = `[${finished + 1}/${total}] ${current.label}`;
    if (cp && cp.total) ptext += ` · ${cp.done}/${cp.total} files (${Math.floor(frac * 100)}%)`;
  }
  $("#progress-text").textContent = ptext;

  const tl = $("#timeline");
  tl.replaceChildren();
  for (const s of job.steps) {
    tl.append(el("li", { class: `tl-item st-${s.state}${s.state === "running" ? " running" : ""}` },
      el("span", { class: "tl-icon", role: "img", title: STATE_TEXT[s.state], "aria-label": STATE_TEXT[s.state], text: STATE_ICON[s.state] || "?" }),
      el("div", { class: "tl-body" },
        el("div", { class: "tl-label", text: s.label }),
        stepDetails(s),
        s.error ? el("div", { class: "tl-error", text: s.error }) : null),
      el("span", { class: "tl-time", text: fmtDuration(s.state === "running" && s.progress ? s.progress.elapsed_s : s.duration_s) })));
  }
  const error = $("#job-error");  // general failure (example: a different run holds the library)
  error.textContent = job.error ? `General failure: ${job.error}` : "";
  error.classList.toggle("hidden", !job.error);
  renderTrash(job);
  updateElapsed();
  clearInterval(state.timer);
  if (state.running) state.timer = setInterval(updateElapsed, 1000);
}

/** "N files are kept (X MB)…" after a run that replaced files. */
function renderTrash(job) {
  const box = $("#job-trash");
  const t = job.trash || {};
  if (!t.files) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  if (state.undone === job.run_id) {
    box.textContent = "↩ Undone: the original files are back.";
    return;
  }
  box.replaceChildren(
    el("span", { text: `The ${t.files} replaced file(s) are kept (${fmtSize(t.bytes || 0)}). ` +
      "To make disk space free, delete them in Results. " }),
    el("button", { id: "btn-job-undo", type: "button", class: "btn-chip",
                   onclick: async () => {
                     if (!await restoreOriginals({ run_id: job.run_id })) return;
                     state.undone = job.run_id;
                     renderTrash(job);
                   } }, "↩ Undo"));
}

/** Progress (the step is running) or result (the step is completed) of a step. */
function stepDetails(s) {
  const p = s.progress;
  if (s.state === "running" && p && p.total) {
    const pct = Math.floor((p.done / p.total) * 100);
    const chips = statChips(p.counts, p.labels);
    return el("div", { class: "tl-progress" },
      el("div", { class: "tl-meta" },
        el("span", { text: `${p.done}/${p.total} files · ${pct}%` }),
        el("span", { text: fmtEta(p.eta_s) })),
      el("div", { class: "progress-track tl-track", "aria-hidden": "true" },
        el("div", { class: "progress-fill", style: `width:${pct}%` })),
      chips.length ? el("div", { class: "tl-stats" }, chips) : null,
      p.current && p.current.length
        ? el("div", { class: "tl-current", title: p.current.join("\n") }, `now: ${p.current.join(", ")}`)
        : null,
      p.tripped ? el("div", { class: "tl-error", text: `Breaker: ${p.tripped}` }) : null);
  }
  const chips = statChips(s.stats, s.labels);
  if (!chips.length && !s.savings && !s.file_report) return null;
  return el("div", {},
    chips.length ? el("div", { class: "tl-stats" }, chips) : null,
    s.savings ? el("div", { class: "tl-savings", text: s.savings }) : null,
    s.file_report
      ? el("a", { class: "tl-report", href: `/api/reports/${encodeURIComponent(s.file_report)}`, target: "_blank", rel: "noopener" },
          icon("file"), ` report for each file (${s.file_report})`)
      : null);
}

function applyProgress(ev) {
  if (!state.job || state.job.id !== ev.job) return;
  const step = state.job.steps.find((s) => s.id === ev.step);
  if (!step) return;
  step.progress = ev.progress;
  renderJob();
}

function updateElapsed() {
  const job = state.job;
  if (!job || !job.started) { $("#elapsed").textContent = ""; return; }
  const end = job.finished || Date.now() / 1000;
  $("#elapsed").textContent = fmtDuration(end - job.started);
}

/* ── log ────────────────────────────────────────────────────────── */

function clearLog() {
  logPending.length = 0;
  $("#log-output").replaceChildren();
  $("#log-trimmed").classList.add("hidden");
  state.logLines = 0;
}

// New lines go in as a batch, one time for each screen frame: with hundreds of lines
// each second, a scroll for each line made the browser calculate the layout each time.
const logPending = [];
let logFlush = 0;

function appendLog(ev) {
  if (ev.job && ev.job !== state.logJob) {
    if (state.logJob) clearLog();  // lines of a new run: start with a clear log
    state.logJob = ev.job;
  }
  logPending.push(ev);
  if (!logFlush) logFlush = requestAnimationFrame(flushLog);
}

// The screen keeps only the end of the log: tell this, and where the other lines are.
function showLogTrimmed() {
  const note = $("#log-trimmed");
  note.textContent = `The screen does not show the older lines. They are in pipeline.log${state.logDir ? `, in ${state.logDir}` : ""}.`;
  note.classList.remove("hidden");
}

function flushLog() {
  logFlush = 0;
  const out = $("#log-output");
  const minLevel = LEVELS[$("#log-level").value];
  const all = logPending.splice(0);
  const batch = all.slice(-MAX_LOG_LINES);
  if (state.logLines + all.length > MAX_LOG_LINES) showLogTrimmed();
  const frag = document.createDocumentFragment();
  for (const ev of batch) frag.append(logLine(ev, minLevel));
  out.append(frag);
  state.logLines += batch.length;
  while (state.logLines > MAX_LOG_LINES && out.firstElementChild) {
    out.firstElementChild.remove();
    state.logLines -= 1;
  }
  if ($("#log-follow").checked) {
    const box = $("#log-container");
    box.scrollTop = box.scrollHeight;
  }
}

function logLine(ev, minLevel) {
  const line = el("div", { class: `log-line lv-${ev.level}`, "data-lv": LEVELS[ev.level] || 20 },
    el("span", { class: "log-ts", text: fmtTime(ev.ts) }),
    el("span", { class: "log-lv", text: ev.level }),
    el("span", { class: "log-src", title: ev.logger, text: ev.logger }),
    el("span", { class: "log-msg", text: ev.msg }));
  if ((LEVELS[ev.level] || 20) < minLevel) line.classList.add("hidden");
  return line;
}

function filterLog() {
  const minLevel = LEVELS[$("#log-level").value];
  for (const line of $("#log-output").children) {
    line.classList.toggle("hidden", Number(line.dataset.lv) < minLevel);
  }
}

/* ── events of the server ───────────────────────────────────────── */

function setServerStatus(online, text = null) {
  const b = $("#server-status");
  b.className = `badge ${online ? "badge-ok" : "badge-error"}`;
  b.textContent = text || (online ? "Connected" : "No connection");
}

// An error answer (401, 5xx) closes the EventSource permanently: the browser does not try
// again. The page tries, with a longer wait each time, and tells what to do if the token changed.
const RECONNECT_FIRST_MS = 1000;
const RECONNECT_MAX_MS = 30000;
let reconnectDelay = RECONNECT_FIRST_MS;
let reconnectTimer = null;

function showSessionAlert(show) {
  $("#session-alert").classList.toggle("hidden", !show);
}

async function onEventsClosed(src) {
  let status = 0;
  try {
    status = (await fetch("/api/info", { cache: "no-store" })).status;
  } catch { /* no answer: the server is off */ }
  if (src !== state.source || reconnectTimer) return;  // connected again or scheduled already
  const lostToken = status === 401;
  showSessionAlert(lostToken);
  setServerStatus(false, lostToken ? "No access" : null);
  // Also without a token, try again: the new address in a different tab is valid for this one.
  reconnectTimer = setTimeout(() => { reconnectTimer = null; connectEvents(); }, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
}

function connectEvents() {
  if (state.source) state.source.close();
  const src = new EventSource(
    `/api/events?since=${state.lastSeq}&instance=${encodeURIComponent(state.instance)}`);
  state.source = src;
  src.onopen = () => {
    reconnectDelay = RECONNECT_FIRST_MS;
    showSessionAlert(false);
    setServerStatus(true);
  };
  src.onerror = () => {
    if (src.readyState === EventSource.CLOSED) {
      onEventsClosed(src);
    } else {
      setServerStatus(false);  // CONNECTING: the browser tries again
    }
  };
  const track = (handler) => (msg) => {
    const ev = JSON.parse(msg.data);
    state.lastSeq = Math.max(state.lastSeq, ev.seq);
    handler(ev);
  };
  src.addEventListener("hello", (msg) => onHello(JSON.parse(msg.data)));
  src.addEventListener("log", track(appendLog));
  src.addEventListener("step", track((ev) => applyStep(ev.step)));
  src.addEventListener("progress", track(applyProgress));
  src.addEventListener("job", track((ev) => applyJob(ev.job)));
  src.addEventListener("tool", track((ev) => applyToolEvent(ev.event)));
  src.addEventListener("toolsjob", track((ev) => applyToolsJob(ev.job)));
  src.addEventListener("cmd", track(applyCmdEvent));
  src.addEventListener("cmdjob", track((ev) => applyCmdJob(ev.job)));
}

// The server sends "hello" on each connection. If the ID changed, the server started again:
// the event numbers start from zero and the state of the screen is old.
async function onHello(hello) {
  const restarted = state.instance && hello.instance !== state.instance;
  state.instance = hello.instance;
  if (!restarted) return;
  state.lastSeq = hello.from;
  state.running = false;
  state.job = null;
  clearLog();
  state.logJob = null;
  renderJob();
  refreshRunButton();
  toast("The server started again. The screen is up to date.");
  toolsState.busy = false;
  refreshRunButton();
  syncCommandState();
  try {
    await Promise.all([loadInfo(), loadSteps()]);
    const snap = await api("/api/status");
    if (snap.job && (!state.job || state.job.id !== snap.job.id)) applyJob(snap.job);
  } catch { /* the SSE tries again */ }
  loadReports();
  loadEnv();
}

/* ── tools and reports ──────────────────────────────────────────── */

async function loadEnv() {
  const btn = $("#btn-env");
  const list = $("#env-list");
  const badge = $("#env-badge");
  btn.disabled = true;
  list.replaceChildren(el("li", { class: "muted", text: "Checking…" }));
  try {
    const data = await api("/api/env");
    list.replaceChildren();
    let missing = 0;
    let neededMissing = 0;  // missing, and a step cannot run without it (ToolSpec.needed_by)
    for (const t of data.tools) {
      const ok = t.found && t.version_ok;
      if (!ok) missing += 1;
      if (!ok && t.needed_for) neededMissing += 1;
      const status = ok ? "ok" : (t.required ? "missing" : "pending");
      const note = !t.found ? (t.required ? "required" : (t.needed_for ? `necessary for: ${t.needed_for}` : "optional"))
        : (!t.version_ok ? `v${t.version} < v${t.min_version}` : (t.version ? `v${t.version}` : "ok"));
      list.append(el("li", { class: "tool-row" },
        el("span", { class: `dot dot-${status}` }),
        el("div", {},
          el("div", { class: "tool-name", text: t.name }),
          !ok && t.hint ? el("div", { class: "tool-hint", text: t.hint }) : null),
        el("span", { class: "tool-ver", text: note })));
    }
    // In the menu, only what prevents a step: a missing optional tool needs no action.
    $("#nav-tools-state").textContent = data.critical || neededMissing ? "missing tool" : "";
    if (data.critical) {
      badge.className = "badge badge-error";
      badge.textContent = "A required tool is missing";
    } else if (neededMissing) {
      badge.className = "badge badge-warn";
      badge.textContent = neededMissing === 1 ? "1 tool of a manual step is missing" : `${neededMissing} tools of manual steps are missing`;
    } else if (missing) {
      badge.className = "badge badge-warn";
      badge.textContent = missing === 1 ? "1 optional tool is missing" : `${missing} optional tools are missing`;
    } else {
      badge.className = "badge badge-ok";
      badge.textContent = "All the tools are ready";
    }
  } catch (e) {
    list.replaceChildren(el("li", { class: "muted", text: e.message }));
    badge.className = "badge badge-dim";
    badge.textContent = "Cannot check the tools";
  } finally {
    btn.disabled = false;
  }
}

async function loadReports() {
  const list = $("#report-list");
  try {
    const data = await api("/api/reports");
    list.replaceChildren();
    if (!data.files.length) {
      list.append(el("li", { class: "muted", text: data.folder ? "There are no reports yet." : "The folder of reports is not configured." }));
      return;
    }
    const since = state.job && state.job.started ? state.job.started - 1 : Infinity;
    for (const f of data.files) {
      list.append(el("li", { class: `report-row${f.mtime >= since ? " fresh" : ""}` },
        el("a", { href: `/api/reports/${encodeURIComponent(f.name)}`, target: "_blank", rel: "noopener",
                  title: `${f.name} · ${new Date(f.mtime * 1000).toLocaleString("en-GB")}` },
          el("span", { class: "report-name", text: f.name }),
          el("span", { class: "report-meta", text: fmtSize(f.size) }))));
    }
  } catch (e) {
    list.replaceChildren(el("li", { class: "muted", text: e.message }));
  }
}

let previewListRequest = 0;

async function loadPreviewLists() {
  const mine = ++previewListRequest;
  try {
    const folder = $("#pv-folder").value;
    const [imgs, pres] = await Promise.all([
      api(`/api/imaging/images?folder=${encodeURIComponent(folder)}&q=${encodeURIComponent($("#pv-filter").value)}`),
      api("/api/imaging/presets"),
    ]);
    if (mine !== previewListRequest) return;  // the folder changed during the load
    $("#pv-image").replaceChildren(...imgs.images.map((i) => el("option", { value: i, text: i })));
    $("#pv-count").textContent = imgs.total > imgs.images.length
      ? `${imgs.images.length} of ${imgs.total} are in the list: filter by name to find the others.` : "";
    const current = $("#pv-preset").value;
    $("#pv-preset").replaceChildren(...pres.presets.map((p) => el("option", { value: p, text: p })));
    if (current) $("#pv-preset").value = current;
  } catch (e) {
    if (mine === previewListRequest) $("#pv-image").replaceChildren(el("option", { value: "", text: e.message }));
  }
}

async function showPreview() {
  const btn = $("#btn-preview");
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = "Working…";
  const asked = { folder: $("#pv-folder").value, image: $("#pv-image").value, preset: $("#pv-preset").value };
  try {
    const data = await api("/api/imaging/preview", { method: "POST", body: asked });
    // The selection changed while ImageMagick operated: do not show the preview of a different picture.
    if (asked.folder !== $("#pv-folder").value || asked.image !== $("#pv-image").value
        || asked.preset !== $("#pv-preset").value) return;
    $("#pv-before").src = `/api/imaging/preview/${data.before}`;
    $("#pv-after").src = `/api/imaging/preview/${data.after}`;
    $("#pv-compare").classList.remove("hidden");
    syncPreviewWidth();
  } catch (e) {
    toast(`Preview: ${e.message}`, true);
  } finally {
    btn.textContent = label;
    btn.disabled = false;
  }
}

function syncPreviewWidth() {
  // Styles only by CSSOM (CSP without 'unsafe-inline').
  const pct = $("#pv-slider").value;
  $("#pv-after-wrap").style.setProperty("width", `${pct}%`);
  $("#pv-after").style.setProperty("width", `${$("#pv-before").clientWidth}px`);
}

async function reloadConfig() {
  try {
    await api("/api/config/reload", { method: "POST" });
    await Promise.all([loadInfo(), loadSteps(), loadReports()]);
    toast("The configuration is loaded again.");
  } catch (e) { toast(e.message, true); }
}


/* ── missing tools before a run ─────────────────────────────────── */

function openMissing(payload, steps) {
  const list = $("#missing-list");
  list.replaceChildren();
  const ids = new Set();
  for (const s of steps) {
    for (const t of s.missing_tools) {
      ids.add(t.id);
      list.append(el("li", { class: "danger" }, el("b", { text: `${s.label}: ` }), `missing: ${t.label}`));
    }
  }
  $("#btn-missing-run").onclick = () => { closeMissing(); proceedRun(payload); };
  $("#btn-missing-install").onclick = () => { closeMissing(); openTools([...ids]); };
  rememberOpener("missing");
  $("#missing-overlay").classList.remove("hidden");
  $("#btn-missing-install").focus();
}

function closeMissing() {
  $("#missing-overlay").classList.add("hidden");
  restoreFocus("missing");
}

/* ── tools screen ───────────────────────────────────────────────── */

const toolsState = {
  data: null,        // answer from /api/tools
  selected: new Set(),
  plan: null,        // answer from /api/tools/plan, before the confirmation
  busy: false,
  bars: new Map(),   // tool → element of the bar
};

const ORIGIN = { config: "Settings", managed: "EmuPipeline", legacy: "/opt (manual)", path: "system" };

function currentPrefix() {
  const r = document.querySelector('input[name="tools-prefix"]:checked');
  return r ? r.value : "auto";
}

async function openTools(preselect = []) {
  rememberOpener("tools");
  $("#tools-overlay").classList.remove("hidden");
  toolsState.selected = new Set(preselect);
  resetPlan();
  await loadTools();
  loadDoctor();
  $("#btn-tools-close").focus();
}

function closeTools() {
  $("#tools-overlay").classList.add("hidden");
  resetPlan();
  restoreFocus("tools");
}

async function loadTools() {
  try {
    const data = await api("/api/tools");
    toolsState.data = data;
    toolsState.busy = data.running;
    refreshRunButton();
    $("#tools-os").textContent = `${data.os.name}${data.os.atomic ? " (immutable system)" : ""}`;
    const opts = data.prefix.options;
    $("#prefix-user-path").textContent = shortPath(opts.user.root, 40);
    $("#prefix-system-path").textContent = shortPath(opts.system.root, 40);
    const sysRadio = document.querySelector('input[name="tools-prefix"][value="system"]');
    const sysLabel = sysRadio.closest(".prefix-opt");
    const sysNeedsPwd = opts.system.needs_root && !data.prefix.is_root;
    const sysBlocked = sysNeedsPwd && !data.prefix.pkexec;
    sysRadio.disabled = sysBlocked;
    sysLabel.classList.toggle("disabled", sysBlocked);
    $("#prefix-system-note").textContent = sysBlocked
      ? "A password is necessary, but pkexec is not available. Use the terminal with sudo."
      : sysNeedsPwd ? "The administrator password is necessary." : "No password (you have the permission already).";
    if (!document.querySelector('input[name="tools-prefix"]:checked')) {
      const preferred = data.prefix.default === "system" && !sysBlocked ? "system" : "user";
      document.querySelector(`input[name="tools-prefix"][value="${preferred}"]`).checked = true;
    }
    renderTools();
  } catch (e) {
    $("#tools-rows").replaceChildren(el("tr", {}, el("td", { colspan: "6", class: "muted", text: e.message })));
  }
}

function stepLabel(id) {
  const s = state.steps.find((x) => x.id === id);
  return s ? s.label : (id === "catalog" ? "Catalog" : id);
}

function renderTools() {
  const rows = $("#tools-rows");
  rows.replaceChildren();
  for (const t of toolsState.data.tools) {
    const ok = t.found && t.version_ok;
    const status = ok ? "ok" : (t.found ? "pending" : "missing");
    const check = el("input", {
      type: "checkbox", value: t.id, checked: toolsState.selected.has(t.id),
      disabled: !t.installable || toolsState.busy, "aria-label": `Select ${t.label}`,
      onchange: (e) => { e.target.checked ? toolsState.selected.add(t.id) : toolsState.selected.delete(t.id); resetPlan(); },
    });
    const where = t.path
      ? el("div", { class: "tool-where", title: t.path },
          el("span", { class: `tool-origin ${t.origin}`, text: ORIGIN[t.origin] || t.origin }), shortPath(t.path, 44))
      : el("div", { class: "tool-where", text: "not found" });
    const version = t.version || (t.found ? "—" : "");
    const verText = !t.version_ok && t.min_version ? `${version} (min. ${t.min_version})` : version;
    const actions = el("div", { class: "tool-actions" });
    if (t.installable && !toolsState.busy) {
      actions.append(el("button", { class: "btn-chip", type: "button", text: t.origin === "managed" ? "Update" : "Install",
        onclick: () => { toolsState.selected = new Set([t.id]); renderTools(); requestPlan(t.origin === "managed" ? "update" : "install"); } }));
    }
    if (t.origin === "managed" && !toolsState.busy) {
      actions.append(el("button", { class: "btn-chip", type: "button", text: "Remove", onclick: () => removeTool(t) }));
    }
    rows.append(el("tr", {},
      el("td", {}, check),
      el("td", {}, el("div", { class: "tool-cell-name" },
        el("span", { class: `dot dot-${status}` }),
        el("div", {},
          el("div", { class: "tool-name", text: t.label }),
          el("div", { class: "tool-desc", text: t.description }),
          !t.installable && !t.found && t.package_hint ? el("div", { class: "tool-hint-inline", text: t.package_hint }) : null))),
      el("td", { class: "mono", text: verText }),
      el("td", {}, where),
      el("td", { class: "tool-desc", text: t.used_by.map(stepLabel).join(", ") }),
      el("td", {}, actions)));
  }
  $("#btn-tools-missing").disabled = toolsState.busy;
  updateToolsPrimary();
}

function selectMissingTools() {
  for (const t of toolsState.data.tools) {
    if (t.installable && !(t.found && t.version_ok)) toolsState.selected.add(t.id);
  }
  resetPlan();
  renderTools();
}

async function cancelTools() {
  try {
    const r = await api("/api/cancel", { method: "POST" });
    if (!r.cancelled) toast("Nothing is in progress.");
  } catch (e) { toast(e.message, true); }
}

function updateToolsPrimary() {
  $("#btn-tools-cancel").classList.toggle("hidden", !toolsState.busy);
  const btn = $("#btn-tools-install");
  if (toolsState.busy) {
    btn.textContent = "Installing…";
    btn.disabled = true;
  } else if (toolsState.plan) {
    btn.replaceChildren(...(toolsState.plan.needsPassword ? [icon("lock"), " Install (password necessary)"] : ["▶ Install"]));
    btn.disabled = !toolsState.plan.plans.some((p) => !p.up_to_date);
  } else {
    const n = toolsState.selected.size;
    btn.textContent = n ? `Show the installation plan (${n})` : "Show the installation plan";
    btn.disabled = n === 0;
  }
}

function resetPlan() {
  planRequest += 1;  // a plan that arrives later is not valid
  toolsState.plan = null;
  $("#tools-plan").classList.add("hidden");
  $("#tools-plan").replaceChildren();
  if (toolsState.data) updateToolsPrimary();
}

function onToolsPrimary() {
  const plan = toolsState.plan;
  if (plan) runTools(plan.action, plan.plans.filter((p) => !p.up_to_date).map((p) => p.tool), plan.prefix, plan.latest);
  else requestPlan("install");
}

let planRequest = 0;

async function requestPlan(action) {
  const tools = [...toolsState.selected];
  if (!tools.length) return;
  const mine = ++planRequest;
  const prefix = currentPrefix();
  const latest = $("#tools-latest").checked;
  const box = $("#tools-plan");
  box.classList.remove("hidden");
  box.replaceChildren(el("div", { class: "muted", text: "Looking for the newest version…" }));
  try {
    const data = await api("/api/tools/plan", { method: "POST", body: { action, tools, prefix, latest } });
    if (mine !== planRequest) return;  // a different plan was requested (or the dialog closed)
    const needsPassword = data.prefix.needs_root && !toolsState.data.prefix.is_root;
    // The destination and the version of the plan are installed (not those on the screen at the click).
    toolsState.plan = { action, plans: data.plans, needsPassword, prefix, latest };
    box.replaceChildren(el("h3", { class: "card-title", text: "Plan: examine it before the installation" }));
    for (const p of data.plans) {
      const state = p.up_to_date ? "up to date" : (p.installed_version ? `updates from ${p.installed_version}` : "new installation");
      box.append(el("div", { class: "plan-item" },
        el("b", { text: `${p.label} ${p.version}` }), ` — ${state}`, el("br"),
        el("span", { class: "mono", text: `source: ${p.url}` }), el("br"),
        el("span", { class: "mono", text: `size: ${p.size ? fmtSize(p.size) : "?"} · checksum: ${p.checksum || p.checksum_url ? "checked" : "not published"}` }), el("br"),
        el("span", { class: "mono", text: `destination: ${p.dest}` }), el("br"),
        el("span", { class: "mono", text: `links: ${p.links.join(", ")}` }),
        ...p.conflicts.map((c) => el("div", { class: "plan-warn", text: `⚠ ${c}` })),
        p.note ? el("div", { class: "plan-warn", text: p.note }) : null));
    }
    for (const e of data.errors) {
      box.append(el("div", { class: "plan-item err", text: `${e.tool}: ${e.msg}` }));
    }
    if (needsPassword) box.append(el("div", { class: "plan-warn" }, icon("lock"), " The system will ask for the administrator password."));
  } catch (e) {
    if (mine !== planRequest) return;
    toolsState.plan = null;
    box.replaceChildren(el("div", { class: "plan-item err", text: e.message }));
  }
  updateToolsPrimary();
}

async function removeTool(t) {
  if (!window.confirm(`Remove ${t.label}, which EmuPipeline installed?`)) return;
  await runTools("remove", [t.id]);
}

async function runTools(action, tools, prefix = currentPrefix(), latest = $("#tools-latest").checked) {
  if (!tools.length || toolsState.busy) return;
  // Busy BEFORE the request: a double click sent two, and the second one cleared the
  // progress of the first one.
  toolsState.busy = true;
  $("#tools-bars").replaceChildren();
  $("#tools-log").replaceChildren();
  toolsState.bars.clear();
  renderTools();
  refreshRunButton();
  try {
    await api("/api/tools/run", { method: "POST", body: { action, tools, prefix, latest } });
    $("#tools-progress").classList.remove("hidden");
    resetPlan();
  } catch (e) {
    toolsState.busy = false;
    toast(e.message, true);
  }
  renderTools();
  refreshRunButton();
}

function toolBar(tool) {
  if (!toolsState.bars.has(tool)) {
    const fill = el("div", { class: "progress-fill", style: "width:0%" });
    const pct = el("span", { text: "" });
    const row = el("div", { class: "tool-bar" }, el("span", { text: tool }),
      el("div", { class: "progress-track" }, fill), pct);
    $("#tools-bars").append(row);
    toolsState.bars.set(tool, { row, fill, pct });
  }
  return toolsState.bars.get(tool);
}

function toolsLog(text, cls = "") {
  const box = $("#tools-log");
  box.append(el("div", { class: cls, text }));
  box.scrollTop = box.scrollHeight;
}

function applyToolEvent(ev) {
  $("#tools-progress").classList.remove("hidden");
  const tool = ev.tool || "";
  if (ev.type === "progress" && tool) {
    const bar = toolBar(tool);
    const pct = ev.total ? Math.round((100 * ev.done) / ev.total) : 0;
    bar.fill.style.width = `${pct}%`;
    bar.pct.textContent = ev.total ? `${pct}%` : fmtSize(ev.done);
  } else if (ev.type === "start" && tool) {
    toolBar(tool);
    toolsLog(`${tool}: version ${ev.version}`);
  } else if (ev.type === "done" && tool) {
    const bar = toolBar(tool);
    bar.row.classList.add("done");
    bar.fill.style.width = "100%";
    bar.pct.textContent = "✓";
    toolsLog(`✓ ${tool} ${ev.version} installed.`);
  } else if (ev.type === "removed") {
    toolsLog(`✓ ${tool} removed.`);
  } else if (ev.type === "error") {
    if (tool) { const bar = toolBar(tool); bar.row.classList.add("failed"); bar.pct.textContent = "✗"; }
    toolsLog(`✗ ${tool ? tool + ": " : ""}${ev.msg}`, "err");
  } else if (ev.type === "log") {
    toolsLog(`${tool ? tool + ": " : ""}${ev.msg}`, ev.level === "WARNING" ? "warn" : "");
  } else if (ev.type === "plan" || ev.type === "summary") {
    // the plan was shown already; the summary comes with the event toolsjob
  }
}

async function applyToolsJob(job) {
  toolsState.busy = job.status === "running";
  refreshRunButton();
  if (job.status === "running") return;
  if (job.status === "done") toolsState.selected.clear();
  if (job.status === "cancelled") toast("The installation was cancelled.");
  else toast(job.status === "done" ? "The tools are up to date." : "The installation stopped with an error. See the log.", job.status !== "done");
  updateToolsPrimary();
  if (!$("#tools-overlay").classList.contains("hidden")) await loadTools();
  loadEnv();
  loadSteps();
}

async function loadDoctor() {
  const list = $("#tools-doctor");
  try {
    const data = await api("/api/tools/doctor");
    const marks = { ok: "✓", info: "·", warning: "⚠", missing: "✗" };
    list.replaceChildren(...data.items.map((d) => el("li", {},
      el("span", {}, d.state === "root" ? icon("lock") : marks[d.state] || "?"), el("span", { text: d.item }),
      el("span", { class: "d-detail", text: d.detail }))));
  } catch (e) {
    list.replaceChildren(el("li", { class: "muted", text: e.message }));
  }
}

/* ── start ──────────────────────────────────────────────────────── */

function restorePrefs() {
  const prefs = loadPrefs();
  if (prefs.mode) {
    const radio = document.querySelector(`input[name="mode"][value="${prefs.mode}"]`);
    // Never open in "Run": the user must select the real mode in each session.
    if (radio && prefs.mode !== "normal") radio.checked = true;
  }
  if (prefs.threads) $("#opt-threads").value = prefs.threads;
  if (prefs.errors) $("#opt-errors").value = prefs.errors;
  favState.current = prefs.favorite || "";
}

function bindEvents() {
  $("#btn-run").addEventListener("click", onRunClick);
  $("#btn-cancel").addEventListener("click", cancelRun);
  $("#btn-tools-cancel").addEventListener("click", cancelTools);
  // A new destination or "newest version" makes the plan invalid: examine it again.
  for (const input of document.querySelectorAll('input[name="tools-prefix"], #tools-latest')) {
    input.addEventListener("change", resetPlan);
  }
  $("#btn-reload").addEventListener("click", reloadConfig);
  $("#btn-env").addEventListener("click", loadEnv);
  $("#btn-tools-open").addEventListener("click", () => openTools());
  $("#btn-tools-close").addEventListener("click", closeTools);
  $("#btn-tools-missing").addEventListener("click", selectMissingTools);
  $("#btn-tools-install").addEventListener("click", onToolsPrimary);
  $("#tools-overlay").addEventListener("click", (e) => { if (e.target.id === "tools-overlay") closeTools(); });
  $("#btn-missing-back").addEventListener("click", closeMissing);
  $("#missing-overlay").addEventListener("click", (e) => { if (e.target.id === "missing-overlay") closeMissing(); });
  $("#btn-reports").addEventListener("click", loadReports);
  $("#pv-folder").addEventListener("change", loadPreviewLists);
  let filterWait = 0;
  $("#pv-filter").addEventListener("input", () => {
    clearTimeout(filterWait);
    filterWait = setTimeout(loadPreviewLists, 250);  // wait for the end of the typing
  });
  $("#btn-preview").addEventListener("click", showPreview);
  $("#pv-slider").addEventListener("input", syncPreviewWidth);
  $("#btn-open-reports").addEventListener("click", () => openFolder("output_reports"));
  $("#btn-toast-close").addEventListener("click", hideToast);
  $("#btn-preset-pipeline").addEventListener("click", selectReady);
  $("#btn-preset-none").addEventListener("click", () => setSelection([]));
  $("#btn-clear-log").addEventListener("click", clearLog);
  $("#log-level").addEventListener("change", filterLog);
  $("#btn-confirm-cancel").addEventListener("click", closeConfirm);
  $("#confirm-overlay").addEventListener("click", (e) => { if (e.target.id === "confirm-overlay") closeConfirm(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Tab") { trapTab(e); return; }
    if (e.key !== "Escape") return;
    if (!$("#picker-overlay").classList.contains("hidden")) closePicker();
    else if (!$("#settings-overlay").classList.contains("hidden")) closeSettings();
    else if (!$("#fav-overlay").classList.contains("hidden")) closeFavorite();
    else if (!$("#favdel-overlay").classList.contains("hidden")) closeDeleteFavorite();
    else if (!$("#confirm-overlay").classList.contains("hidden")) closeConfirm();
    else if (!$("#missing-overlay").classList.contains("hidden")) closeMissing();
    else if (!$("#tools-overlay").classList.contains("hidden")) closeTools();
    else if (!$("#cmd-overlay").classList.contains("hidden")) closeCommand();
    else if (!$("#tri-overlay").classList.contains("hidden")) closeTriage();
  });
  for (const r of document.querySelectorAll('input[name="mode"]')) {
    r.addEventListener("change", () => { savePrefs(); refreshRunButton(); renderFavorites(); });
  }
  $("#opt-threads").addEventListener("change", savePrefs);
  $("#opt-errors").addEventListener("change", () => { savePrefs(); renderFavorites(); });
}

/** The cards that need the configuration tell what is missing, not "Loading…". */
function showNotConfigured() {
  const message = "Not configured yet. Fill in the folders in Settings.";
  for (const id of ["tri-summary", "cat-summary", "dats-summary", "orig-summary"]) $(`#${id}`).textContent = message;
  $("#env-list").replaceChildren(el("li", { class: "muted", text: message }));
  $("#pv-image").replaceChildren(el("option", { value: "", text: "Not configured yet" }));
  const badge = $("#env-badge");
  badge.className = "badge badge-warn";
  badge.textContent = "Not configured";
}

async function init() {
  restorePrefs();
  bindAreas();
  bindEvents();
  bindSequence();
  bindSettings();
  bindOriginals();
  bindCommands();
  bindTriage();
  let info = null;
  try {
    await loadFavorites();  // before the steps: the drawing of the list would clear the current favorite
    [info] = await Promise.all([loadInfo(), loadSteps()]);
  } catch (e) {
    toast(`Cannot load: ${e.message}`, true);
  }
  // Without a configuration: open the Settings (EVS-WO-006).
  if (info && info.configured === false) openSettings(ESSENTIALS).catch((e) => toast(e.message, true));
  try {
    const snap = await api("/api/status");
    state.lastSeq = snap.last_seq;
    state.instance = snap.instance || "";
    if (snap.job) {
      applyJob(snap.job);
      state.logJob = snap.job.id;  // the start of its log was written before this page opened
      showLogTrimmed();
    }
  } catch { /* the server is off: the SSE shows the state */ }
  connectEvents();
  syncCommandState();
  loadReports();
  // Without a configuration, the tools and the preview are empty (they load after the first save).
  if (!info || info.configured !== false) {
    loadEnv();
    loadPreviewLists();
    loadOriginals();
    loadCatalog();
    loadDats();
    loadTriage();
  } else {
    showNotConfigured();
  }
}

init();
