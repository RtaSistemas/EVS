/* ============================================================
   EmuPipeline Control Center — app.js
   Sem framework. Fala com /api/* e recebe o andamento por SSE.
   ============================================================ */
"use strict";

const $ = (sel) => document.querySelector(sel);

const state = {
  steps: [],            // metadados vindos de /api/steps
  sequence: [],         // ids dos steps escolhidos, na ordem em que rodam
  job: null,            // última execução conhecida
  running: false,
  lastSeq: 0,
  instance: "",          // id do processo do servidor (muda quando ele reinicia)
  source: null,         // EventSource
  logLines: 0,
  logJob: null,         // execução dona das linhas do log (uma nova limpa o log)
  logDir: "",           // paths.output_logs, para dizer onde está o log inteiro
  timer: null,
};

const MAX_LOG_LINES = 3000;
const LEVELS = { DEBUG: 10, INFO: 20, WARNING: 30, ERROR: 40, CRITICAL: 50 };
const STATE_ICON = { pending: "○", running: "►", done: "✓", error: "✗", skipped: "–", cancelled: "■" };
const STATE_TEXT = { pending: "aguardando", running: "rodando", done: "concluído", error: "erro",
                     skipped: "pulado", cancelled: "cancelado" };
const JOB_BADGE = {
  queued:    ["badge-run",   "Na fila"],
  running:   ["badge-run",   "Rodando"],
  done:      ["badge-ok",    "Concluído"],
  failed:    ["badge-error", "Com erro"],
  cancelled: ["badge-warn",  "Cancelado"],
};
const MODE_INFO = {
  "dry-run": { button: "▶ Simular",  help: "Simulação: os steps só registram no log o que fariam. Nenhum arquivo muda." },
  "audit":   { button: "▶ Auditar",  help: "Auditoria: nenhum arquivo muda. No fim, grava audit_report.html com cada ação planejada." },
  "normal":  { button: "▶ Executar", help: "Execução real: os arquivos mudam. Simule ou audite antes." },
};
const STORE_KEY = "emupipeline.cc.v1";

/* ── utilidades ─────────────────────────────────────────────────── */

/** Desenho de icons/<name>.svg na cor do texto; quem usa diz o nome em texto ou aria-label. */
function icon(name) {
  return el("span", { class: `ico ico-${name}`, "aria-hidden": "true" });
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    // CSP sem 'unsafe-inline': estilo só pelo CSSOM, nunca pelo atributo style (T15).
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
  try { data = await res.json(); } catch { /* resposta sem JSON */ }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    if (!detail && data && Array.isArray(data.errors)) {
      detail = data.errors.map((e) => `${e.field}: ${e.message}`).join("; ");
    }
    throw Object.assign(new Error(detail || `Erro ${res.status}`), { status: res.status });
  }
  return data;
}

// Diálogos pelo teclado: cada um lembra quem o abriu e devolve o foco ao fechar.
const dialogOpeners = new Map();
function rememberOpener(overlay) {
  if (!dialogOpeners.has(overlay)) dialogOpeners.set(overlay, document.activeElement);
}
function restoreFocus(overlay) {
  const opener = dialogOpeners.get(overlay);
  dialogOpeners.delete(overlay);
  if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
}

// Diálogos abertos, do mais de cima para o de baixo (a mesma ordem do Esc).
const DIALOG_ORDER = ["picker", "settings", "fav", "favdel", "confirm", "missing", "tools", "cmd", "tri"];
const FOCUSABLE_IN_DIALOG = "a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])";

function topDialog() {
  for (const name of DIALOG_ORDER) {
    const overlay = document.getElementById(`${name}-overlay`);
    if (overlay && !overlay.classList.contains("hidden")) return overlay.querySelector(".modal");
  }
  return null;
}

/* Tab e Shift+Tab ficam dentro do diálogo de cima (o fundo não recebe o foco). */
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
  // Um erro fica até ser fechado; um aviso, o tempo de ler (15 letras por segundo).
  if (!isError) toastTimer = setTimeout(hideToast, Math.max(4000, message.length * 67));
}

function hideToast() {
  $("#toast").classList.add("hidden");
}

/* Fala com o leitor de tela (a região existe desde o começo: só assim a mudança é lida). */
function announce(message, isError = false) {
  const box = $(isError ? "#announce-error" : "#announce");
  box.textContent = "";
  setTimeout(() => { box.textContent = message; }, 50);
}

function fmtTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString("pt-BR", { hour12: false });
}

function fmtDuration(seconds) {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return m < 60 ? `${m}m${String(s).padStart(2, "0")}s` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}m`;
}

/** Corta o começo de um caminho longo e mantém o fim, que é a parte que importa. */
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

/** "faltam cerca de 4 min" a partir de segundos (null = ainda sem estimativa). */
function fmtEta(seconds) {
  if (seconds === null || seconds === undefined) return "";
  if (seconds < 60) return "faltam menos de 1 min";
  const m = Math.round(seconds / 60);
  return m < 60 ? `faltam cerca de ${m} min` : `faltam cerca de ${Math.floor(m / 60)} h ${m % 60} min`;
}

// Estatísticas que guardam bytes (aparecem na linha de economia, não como contagem).
const SIZE_KEYS = new Set(["bytes_before", "bytes_after"]);

/** Chips "otimizados 110 · pulados — já estão em H.265 1951". */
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
  } catch { /* armazenamento indisponível */ }
}

/* ── configuração e pastas ──────────────────────────────────────── */

async function loadInfo() {
  const info = await api("/api/info");
  $("#app-version").textContent = `v${info.version}`;
  const alert = $("#config-alert");
  alert.classList.toggle("alert-missing", info.configured === false);
  if (info.config_error) {
    alert.textContent = info.configured === false
      ? "Nada configurado ainda: preencha as Configurações (as pastas, no mínimo) e grave."
      : `Configuração com problema: ${info.config_error}`;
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
    list.append(el("li", { class: "muted", text: "Sem configuração." }));
    return info;
  }
  const statusText = { ok: "existe", missing: "não existe", pending: "será criado", unset: "não configurado" };
  for (const p of info.paths) {
    const row = el("li", { class: "path-row", title: `${p.path || "—"} (${statusText[p.status]})` },
      el("span", { class: `dot dot-${p.status}`, role: "img", "aria-label": statusText[p.status] }),
      el("span", { class: "path-text" },
        el("span", { class: "path-label", text: p.label }),
        el("span", { class: "path-value", text: p.path ? shortPath(p.path) : "não configurado" })),
      p.status === "ok" || p.status === "pending"
        ? el("button", { class: "btn-chip", type: "button", title: "Abrir pasta",
                         "aria-label": `Abrir pasta ${p.label}`, onclick: () => openFolder(p.key) }, icon("folder"))
        : el("span"));
    list.append(row);
  }
  return info;
}

async function openFolder(key) {
  try {
    const r = await api("/api/open-folder", { method: "POST", body: { key } });
    if (!r.opened) toast(r.detail || "Não foi possível abrir a pasta.", true);
  } catch (e) { toast(e.message, true); }
}

/* ── steps ──────────────────────────────────────────────────────── */

/* Step automático que tem a pasta e o programa de que precisa. */
function stepReady(s) {
  return s.in_pipeline && !s.missing_paths.length && !s.missing_tools.length;
}

/* Marca os prontos e diz o que ficou de fora e por quê. */
function selectReady() {
  setSelection(state.steps.filter(stepReady).map((s) => s.id));
  const left = state.steps.filter((s) => s.in_pipeline && !stepReady(s));
  if (left.length) {
    toast(`Ficaram de fora: ${left.map((s) => `${s.label} (falta ${
      [...s.missing_paths, ...s.missing_tools].map((m) => m.label).join(", ")})`).join("; ")}.`);
  }
}

async function loadSteps() {
  const data = await api("/api/steps");
  state.steps = data.steps;
  const prefs = loadPrefs();
  // `selected`: o que uma versão anterior guardava, sem a ordem.
  state.sequence = prefs.sequence ? prefs.sequence.filter(stepById)
    : byPlace(prefs.selected || state.steps.filter(stepReady).map((s) => s.id));
  const selected = new Set(state.sequence);

  // Grupos e steps na ordem recomendada, como o servidor mandou.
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
      if (!s.in_pipeline) tags.push(el("span", { class: "tag", title: "Não entra no --pipeline do terminal: você escolhe quando rodar", text: "manual" }));
      if (s.warnings.length) tags.push(el("span", { class: "tag", title: s.warnings.join("\n"), text: "muda arquivos" }));
      for (const m of s.missing_paths) {
        tags.push(el("span", { class: "tag tag-missing", title: `${m.key} não está configurado ou não existe`, text: `falta: ${m.label}` }));
      }
      for (const t of s.missing_tools || []) {
        tags.push(el("span", { class: "tag tag-missing", title: `${t.label} não foi encontrado`, text: `falta ${t.id}` }));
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
    btn.textContent = "Rodando…";
    btn.disabled = true;
    btn.title = "";
  } else {
    const n = selectedSteps().length;
    // Instalação ou comando rodando: o servidor recusaria (409); espere terminar.
    const busy = toolsState.busy ? "Espere a instalação de ferramentas terminar."
      : cmdState.running || cmdState.starting ? "Espere o comando em andamento terminar." : "";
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

/* ── execução ───────────────────────────────────────────────────── */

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
  if (state.preparing) return;  // clique duplo: um pedido só
  const payload = buildPayload();
  if (!payload.steps.length) return;
  state.preparing = true;
  try {
    // Avisos ("muda arquivos") e ferramentas que faltam vêm da config de AGORA:
    // ela pode ter mudado depois que a página abriu (Configurações, outra aba, terminal).
    await loadSteps();
  } catch (e) {
    toast(`Não consegui conferir os steps: ${e.message}`, true);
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
    list.append(el("li", {}, "Os steps escolhidos gravam o resultado nas pastas de saída. Os arquivos de entrada não mudam."));
  }
  for (const s of risky) {
    for (const w of s.warnings) {
      list.append(el("li", { class: "danger" }, el("b", { text: `${s.label}: ` }), w));
    }
  }
  for (const text of orderWarnings(payload.steps.filter(stepById))) {
    list.append(el("li", {}, el("b", { text: "Ordem: " }), text));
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
    // O log não é limpo aqui: uma recusa (409) apagaria o da execução anterior.
    // A primeira linha da execução nova limpa o log (appendLog).
    const r = await api("/api/run", { method: "POST", body: payload });
    savePrefs();
    // Um job curto pode terminar antes desta resposta chegar. Se o SSE já
    // mostrou este job, o estado dele é mais novo que o da resposta.
    if (!state.job || state.job.id !== r.job.id) applyJob(r.job);
  } catch (e) {
    toast(e.message, true);
  }
}

async function cancelRun() {
  try {
    const r = await api("/api/cancel", { method: "POST" });
    if (r.cancelled) toast("Cancelamento pedido. Os arquivos em andamento terminam; nenhum outro começa.");
  } catch (e) { toast(e.message, true); }
}

/* ── andamento ──────────────────────────────────────────────────── */

function applyJob(job) {
  const wasRunning = state.running;
  state.job = job;
  state.running = job && (job.status === "running" || job.status === "queued");
  renderJob();
  refreshRunButton();
  if (wasRunning !== state.running && state.steps.length) renderSequence();
  if (wasRunning && !state.running && job) {
    const msg = { done: "Execução concluída.", failed: "Execução terminou com erro.", cancelled: "Execução cancelada." }[job.status];
    if (msg) toast(msg, job.status === "failed");
    loadReports();
    loadOriginals();
    loadTriage();
    refreshAfterRun();
  }
}

/** A execução criou pastas: os pontos e os "falta: …" mudam; a seleção e o foco ficam. */
async function refreshAfterRun() {
  savePrefs();
  const active = document.activeElement;
  const focused = active && active.closest("#step-list") ? active.value : null;
  try {
    await Promise.all([loadInfo(), loadSteps()]);
  } catch (e) { toast(e.message, true); }
  if (focused) $(`#step-list input[value="${focused}"]`)?.focus();
  loadPreviewLists();  // as imagens podem ter mudado de formato e de nome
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
    badge.textContent = "Sem execução";
    $("#nav-run-state").textContent = "";
    $("#idle-msg").classList.remove("hidden");
    $("#job-view").classList.add("hidden");
    return;
  }
  $("#idle-msg").classList.add("hidden");
  $("#job-view").classList.remove("hidden");
  const [cls, text] = JOB_BADGE[job.status] || ["badge-dim", job.status];
  const modeLabel = { "dry-run": "simulação", audit: "auditoria", normal: "de verdade" }[job.mode] || job.mode;
  badge.className = `badge ${cls}`;
  badge.textContent = `${text} · ${modeLabel}`;

  const total = job.steps.length;
  const finished = job.steps.filter((s) => !["pending", "running"].includes(s.state)).length;
  const current = job.steps.find((s) => s.state === "running");
  const cp = current && current.progress;
  // Dentro do step atual, a barra avança por arquivo.
  const frac = cp && cp.total ? cp.done / cp.total : 0;
  const percent = total ? Math.round(((finished + frac) / total) * 100) : 0;
  $("#progress-fill").style.width = `${percent}%`;
  $("#progress-bar").setAttribute("aria-valuenow", percent);
  $("#nav-run-state").textContent = state.running ? `${percent}%` : "";
  // Cada step que começa é anunciado; os arquivos, não (seriam milhares).
  const speaking = current ? `${job.id}:${current.id}` : "";
  if (current && state.spoken !== speaking) announce(`Step ${finished + 1} de ${total}: ${current.label}`);
  state.spoken = speaking;
  let ptext = `${finished}/${total} steps`;
  if (current) {
    ptext = `[${finished + 1}/${total}] ${current.label}`;
    if (cp && cp.total) ptext += ` · ${cp.done}/${cp.total} arquivos (${Math.floor(frac * 100)}%)`;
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
  const error = $("#job-error");  // falha geral (ex.: outra execução segura a biblioteca)
  error.textContent = job.error ? `Falha geral: ${job.error}` : "";
  error.classList.toggle("hidden", !job.error);
  renderTrash(job);
  updateElapsed();
  clearInterval(state.timer);
  if (state.running) state.timer = setInterval(updateElapsed, 1000);
}

/** "N arquivos na pasta de originais (X MB)…" depois de uma execução que descartou arquivos. */
function renderTrash(job) {
  const box = $("#job-trash");
  const t = job.trash || {};
  if (!t.files) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  if (state.undone === job.run_id) {
    box.textContent = "↩ Desfeito: os originais voltaram ao lugar.";
    return;
  }
  box.replaceChildren(
    el("span", { text: `Os ${t.files} arquivo(s) de antes estão guardados (${fmtSize(t.bytes || 0)}). ` +
      "Para liberar o espaço, apague-os em Resultados. " }),
    el("button", { id: "btn-job-undo", type: "button", class: "btn-chip",
                   onclick: async () => {
                     if (!await restoreOriginals({ run_id: job.run_id })) return;
                     state.undone = job.run_id;
                     renderTrash(job);
                   } }, "↩ Desfazer"));
}

/** Andamento (step rodando) ou resultado (step terminado) de um step. */
function stepDetails(s) {
  const p = s.progress;
  if (s.state === "running" && p && p.total) {
    const pct = Math.floor((p.done / p.total) * 100);
    const chips = statChips(p.counts, p.labels);
    return el("div", { class: "tl-progress" },
      el("div", { class: "tl-meta" },
        el("span", { text: `${p.done}/${p.total} arquivos · ${pct}%` }),
        el("span", { text: fmtEta(p.eta_s) })),
      el("div", { class: "progress-track tl-track", "aria-hidden": "true" },
        el("div", { class: "progress-fill", style: `width:${pct}%` })),
      chips.length ? el("div", { class: "tl-stats" }, chips) : null,
      p.current && p.current.length
        ? el("div", { class: "tl-current", title: p.current.join("\n") }, `agora: ${p.current.join(", ")}`)
        : null,
      p.tripped ? el("div", { class: "tl-error", text: `Disjuntor: ${p.tripped}` }) : null);
  }
  const chips = statChips(s.stats, s.labels);
  if (!chips.length && !s.savings && !s.file_report) return null;
  return el("div", {},
    chips.length ? el("div", { class: "tl-stats" }, chips) : null,
    s.savings ? el("div", { class: "tl-savings", text: s.savings }) : null,
    s.file_report
      ? el("a", { class: "tl-report", href: `/api/reports/${encodeURIComponent(s.file_report)}`, target: "_blank", rel: "noopener" },
          icon("file"), ` relatório por arquivo (${s.file_report})`)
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

// Linhas novas entram em lote, uma vez por quadro de tela: com centenas de linhas
// por segundo, rolar a cada linha fazia o navegador refazer o layout a cada uma.
const logPending = [];
let logFlush = 0;

function appendLog(ev) {
  if (ev.job && ev.job !== state.logJob) {
    if (state.logJob) clearLog();  // linhas de uma execução nova: começa limpo
    state.logJob = ev.job;
  }
  logPending.push(ev);
  if (!logFlush) logFlush = requestAnimationFrame(flushLog);
}

// A tela guarda só o fim do log: diz isso, e onde está o resto.
function showLogTrimmed() {
  const note = $("#log-trimmed");
  note.textContent = `Há linhas mais antigas que não estão na tela. Elas estão em pipeline.log${state.logDir ? `, em ${state.logDir}` : ""}.`;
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

/* ── eventos do servidor ────────────────────────────────────────── */

function setServerStatus(online, text = null) {
  const b = $("#server-status");
  b.className = `badge ${online ? "badge-ok" : "badge-error"}`;
  b.textContent = text || (online ? "Conectado" : "Sem conexão");
}

// Uma resposta de erro (401, 5xx) fecha o EventSource de vez: o navegador não tenta de
// novo. A página tenta, com espera crescente, e diz o que fazer quando o token mudou.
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
  } catch { /* sem resposta: servidor fora do ar */ }
  if (src !== state.source || reconnectTimer) return;  // já reconectou ou já agendou
  const lostToken = status === 401;
  showSessionAlert(lostToken);
  setServerStatus(false, lostToken ? "Sem acesso" : null);
  // Mesmo sem token, tenta de novo: o endereço novo aberto noutra aba vale para esta.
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
      setServerStatus(false);  // CONNECTING: o próprio navegador tenta de novo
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

// O servidor manda "hello" a cada conexão. Se o id mudou, ele reiniciou:
// a numeração dos eventos recomeçou e o estado da tela ficou velho.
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
  toast("O servidor reiniciou. A tela foi atualizada.");
  toolsState.busy = false;
  refreshRunButton();
  syncCommandState();
  try {
    await Promise.all([loadInfo(), loadSteps()]);
    const snap = await api("/api/status");
    if (snap.job && (!state.job || state.job.id !== snap.job.id)) applyJob(snap.job);
  } catch { /* o SSE tenta de novo */ }
  loadReports();
  loadEnv();
}

/* ── ferramentas e relatórios ───────────────────────────────────── */

async function loadEnv() {
  const btn = $("#btn-env");
  const list = $("#env-list");
  const badge = $("#env-badge");
  btn.disabled = true;
  list.replaceChildren(el("li", { class: "muted", text: "Verificando…" }));
  try {
    const data = await api("/api/env");
    list.replaceChildren();
    let missing = 0;
    let neededMissing = 0;  // faltando e algum step não roda sem ela (ToolSpec.needed_by)
    for (const t of data.tools) {
      const ok = t.found && t.version_ok;
      if (!ok) missing += 1;
      if (!ok && t.needed_for) neededMissing += 1;
      const status = ok ? "ok" : (t.required ? "missing" : "pending");
      const note = !t.found ? (t.required ? "obrigatório" : (t.needed_for ? `precisa: ${t.needed_for}` : "opcional"))
        : (!t.version_ok ? `v${t.version} < v${t.min_version}` : (t.version ? `v${t.version}` : "ok"));
      list.append(el("li", { class: "tool-row" },
        el("span", { class: `dot dot-${status}` }),
        el("div", {},
          el("div", { class: "tool-name", text: t.name }),
          !ok && t.hint ? el("div", { class: "tool-hint", text: t.hint }) : null),
        el("span", { class: "tool-ver", text: note })));
    }
    // No menu, só o que impede algum step: a falta de uma opcional não pede ação.
    $("#nav-tools-state").textContent = data.critical || neededMissing ? "falta algo" : "";
    if (data.critical) {
      badge.className = "badge badge-error";
      badge.textContent = "Falta uma ferramenta obrigatória";
    } else if (neededMissing) {
      badge.className = "badge badge-warn";
      badge.textContent = neededMissing === 1 ? "Falta 1 ferramenta de um step manual" : `Faltam ${neededMissing} ferramentas de steps manuais`;
    } else if (missing) {
      badge.className = "badge badge-warn";
      badge.textContent = missing === 1 ? "Falta 1 ferramenta opcional" : `Faltam ${missing} ferramentas opcionais`;
    } else {
      badge.className = "badge badge-ok";
      badge.textContent = "Todas as ferramentas prontas";
    }
  } catch (e) {
    list.replaceChildren(el("li", { class: "muted", text: e.message }));
    badge.className = "badge badge-dim";
    badge.textContent = "Não consegui verificar";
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
      list.append(el("li", { class: "muted", text: data.folder ? "Nenhum relatório ainda." : "Pasta de relatórios não configurada." }));
      return;
    }
    const since = state.job && state.job.started ? state.job.started - 1 : Infinity;
    for (const f of data.files) {
      list.append(el("li", { class: `report-row${f.mtime >= since ? " fresh" : ""}` },
        el("a", { href: `/api/reports/${encodeURIComponent(f.name)}`, target: "_blank", rel: "noopener",
                  title: `${f.name} · ${new Date(f.mtime * 1000).toLocaleString("pt-BR")}` },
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
    if (mine !== previewListRequest) return;  // trocaram de pasta enquanto carregava
    $("#pv-image").replaceChildren(...imgs.images.map((i) => el("option", { value: i, text: i })));
    $("#pv-count").textContent = imgs.total > imgs.images.length
      ? `Mostrando ${imgs.images.length} de ${imgs.total}: filtre pelo nome para achar as outras.` : "";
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
  btn.textContent = "Preparando…";
  const asked = { folder: $("#pv-folder").value, image: $("#pv-image").value, preset: $("#pv-preset").value };
  try {
    const data = await api("/api/imaging/preview", { method: "POST", body: asked });
    // A escolha mudou enquanto o ImageMagick trabalhava: não mostra a prévia de outra imagem.
    if (asked.folder !== $("#pv-folder").value || asked.image !== $("#pv-image").value
        || asked.preset !== $("#pv-preset").value) return;
    $("#pv-before").src = `/api/imaging/preview/${data.before}`;
    $("#pv-after").src = `/api/imaging/preview/${data.after}`;
    $("#pv-compare").classList.remove("hidden");
    syncPreviewWidth();
  } catch (e) {
    toast(`Prévia: ${e.message}`, true);
  } finally {
    btn.textContent = label;
    btn.disabled = false;
  }
}

function syncPreviewWidth() {
  // Estilo só pelo CSSOM (CSP sem 'unsafe-inline').
  const pct = $("#pv-slider").value;
  $("#pv-after-wrap").style.setProperty("width", `${pct}%`);
  $("#pv-after").style.setProperty("width", `${$("#pv-before").clientWidth}px`);
}

async function reloadConfig() {
  try {
    await api("/api/config/reload", { method: "POST" });
    await Promise.all([loadInfo(), loadSteps(), loadReports()]);
    toast("Config recarregado.");
  } catch (e) { toast(e.message, true); }
}


/* ── faltam ferramentas antes de executar ───────────────────────── */

function openMissing(payload, steps) {
  const list = $("#missing-list");
  list.replaceChildren();
  const ids = new Set();
  for (const s of steps) {
    for (const t of s.missing_tools) {
      ids.add(t.id);
      list.append(el("li", { class: "danger" }, el("b", { text: `${s.label}: ` }), `falta ${t.label}`));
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

/* ── tela de ferramentas ────────────────────────────────────────── */

const toolsState = {
  data: null,        // resposta de /api/tools
  selected: new Set(),
  plan: null,        // resposta de /api/tools/plan aguardando confirmação
  busy: false,
  bars: new Map(),   // tool → elemento da barra
};

const ORIGIN = { config: "Configurações", managed: "EmuPipeline", legacy: "/opt (manual)", path: "sistema" };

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
    $("#tools-os").textContent = `${data.os.name}${data.os.atomic ? " (sistema imutável)" : ""}`;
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
      ? "Precisa de senha, mas o pkexec não está disponível. Use o terminal com sudo."
      : sysNeedsPwd ? "Pede a senha de administrador." : "Sem senha (você já tem permissão).";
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
  return s ? s.label : (id === "catalog" ? "Catálogo" : id);
}

function renderTools() {
  const rows = $("#tools-rows");
  rows.replaceChildren();
  for (const t of toolsState.data.tools) {
    const ok = t.found && t.version_ok;
    const status = ok ? "ok" : (t.found ? "pending" : "missing");
    const check = el("input", {
      type: "checkbox", value: t.id, checked: toolsState.selected.has(t.id),
      disabled: !t.installable || toolsState.busy, "aria-label": `Selecionar ${t.label}`,
      onchange: (e) => { e.target.checked ? toolsState.selected.add(t.id) : toolsState.selected.delete(t.id); resetPlan(); },
    });
    const where = t.path
      ? el("div", { class: "tool-where", title: t.path },
          el("span", { class: `tool-origin ${t.origin}`, text: ORIGIN[t.origin] || t.origin }), shortPath(t.path, 44))
      : el("div", { class: "tool-where", text: "não encontrado" });
    const version = t.version || (t.found ? "—" : "");
    const verText = !t.version_ok && t.min_version ? `${version} (mín. ${t.min_version})` : version;
    const actions = el("div", { class: "tool-actions" });
    if (t.installable && !toolsState.busy) {
      actions.append(el("button", { class: "btn-chip", type: "button", text: t.origin === "managed" ? "Atualizar" : "Instalar",
        onclick: () => { toolsState.selected = new Set([t.id]); renderTools(); requestPlan(t.origin === "managed" ? "update" : "install"); } }));
    }
    if (t.origin === "managed" && !toolsState.busy) {
      actions.append(el("button", { class: "btn-chip", type: "button", text: "Remover", onclick: () => removeTool(t) }));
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
    if (!r.cancelled) toast("Nada em andamento para cancelar.");
  } catch (e) { toast(e.message, true); }
}

function updateToolsPrimary() {
  $("#btn-tools-cancel").classList.toggle("hidden", !toolsState.busy);
  const btn = $("#btn-tools-install");
  if (toolsState.busy) {
    btn.textContent = "Instalando…";
    btn.disabled = true;
  } else if (toolsState.plan) {
    btn.replaceChildren(...(toolsState.plan.needsPassword ? [icon("lock"), " Instalar (pede senha)"] : ["▶ Instalar"]));
    btn.disabled = !toolsState.plan.plans.some((p) => !p.up_to_date);
  } else {
    const n = toolsState.selected.size;
    btn.textContent = n ? `Ver plano de instalação (${n})` : "Ver plano de instalação";
    btn.disabled = n === 0;
  }
}

function resetPlan() {
  planRequest += 1;  // um plano que ainda está chegando não vale mais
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
  box.replaceChildren(el("div", { class: "muted", text: "Consultando a versão mais nova…" }));
  try {
    const data = await api("/api/tools/plan", { method: "POST", body: { action, tools, prefix, latest } });
    if (mine !== planRequest) return;  // outro plano foi pedido (ou o diálogo fechou)
    const needsPassword = data.prefix.needs_root && !toolsState.data.prefix.is_root;
    // O destino e a versão do plano são os que serão instalados (não os da tela na hora do clique).
    toolsState.plan = { action, plans: data.plans, needsPassword, prefix, latest };
    box.replaceChildren(el("h3", { class: "card-title", text: "Plano: confira antes de instalar" }));
    for (const p of data.plans) {
      const state = p.up_to_date ? "já está na versão mais nova" : (p.installed_version ? `atualiza de ${p.installed_version}` : "nova instalação");
      box.append(el("div", { class: "plan-item" },
        el("b", { text: `${p.label} ${p.version}` }), ` — ${state}`, el("br"),
        el("span", { class: "mono", text: `origem: ${p.url}` }), el("br"),
        el("span", { class: "mono", text: `tamanho: ${p.size ? fmtSize(p.size) : "?"} · checksum: ${p.checksum || p.checksum_url ? "conferido" : "não publicado"}` }), el("br"),
        el("span", { class: "mono", text: `destino: ${p.dest}` }), el("br"),
        el("span", { class: "mono", text: `links: ${p.links.join(", ")}` }),
        ...p.conflicts.map((c) => el("div", { class: "plan-warn", text: `⚠ ${c}` })),
        p.note ? el("div", { class: "plan-warn", text: p.note }) : null));
    }
    for (const e of data.errors) {
      box.append(el("div", { class: "plan-item err", text: `${e.tool}: ${e.msg}` }));
    }
    if (needsPassword) box.append(el("div", { class: "plan-warn" }, icon("lock"), " O sistema vai pedir a senha de administrador."));
  } catch (e) {
    if (mine !== planRequest) return;
    toolsState.plan = null;
    box.replaceChildren(el("div", { class: "plan-item err", text: e.message }));
  }
  updateToolsPrimary();
}

async function removeTool(t) {
  if (!window.confirm(`Remover ${t.label} instalado pelo EmuPipeline?`)) return;
  await runTools("remove", [t.id]);
}

async function runTools(action, tools, prefix = currentPrefix(), latest = $("#tools-latest").checked) {
  if (!tools.length || toolsState.busy) return;
  // Ocupado ANTES do pedido: um clique duplo mandava dois e o segundo limpava o
  // andamento do primeiro.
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
    toolsLog(`${tool}: versão ${ev.version}`);
  } else if (ev.type === "done" && tool) {
    const bar = toolBar(tool);
    bar.row.classList.add("done");
    bar.fill.style.width = "100%";
    bar.pct.textContent = "✓";
    toolsLog(`✓ ${tool} ${ev.version} instalado.`);
  } else if (ev.type === "removed") {
    toolsLog(`✓ ${tool} removido.`);
  } else if (ev.type === "error") {
    if (tool) { const bar = toolBar(tool); bar.row.classList.add("failed"); bar.pct.textContent = "✗"; }
    toolsLog(`✗ ${tool ? tool + ": " : ""}${ev.msg}`, "err");
  } else if (ev.type === "log") {
    toolsLog(`${tool ? tool + ": " : ""}${ev.msg}`, ev.level === "WARNING" ? "warn" : "");
  } else if (ev.type === "plan" || ev.type === "summary") {
    // o plano já foi mostrado; o resumo vem pelo evento toolsjob
  }
}

async function applyToolsJob(job) {
  toolsState.busy = job.status === "running";
  refreshRunButton();
  if (job.status === "running") return;
  if (job.status === "done") toolsState.selected.clear();
  if (job.status === "cancelled") toast("Instalação cancelada.");
  else toast(job.status === "done" ? "Ferramentas atualizadas." : "A instalação terminou com erro. Veja o log.", job.status !== "done");
  updateToolsPrimary();
  if (!$("#tools-overlay").classList.contains("hidden")) await loadTools();
  loadEnv();
  loadSteps();
}

async function loadDoctor() {
  const list = $("#tools-doctor");
  try {
    const data = await api("/api/tools/doctor");
    const marks = { ok: "✓", info: "·", aviso: "⚠", falta: "✗" };
    list.replaceChildren(...data.items.map((d) => el("li", {},
      el("span", {}, d.state === "root" ? icon("lock") : marks[d.state] || "?"), el("span", { text: d.item }),
      el("span", { class: "d-detail", text: d.detail }))));
  } catch (e) {
    list.replaceChildren(el("li", { class: "muted", text: e.message }));
  }
}

/* ── início ─────────────────────────────────────────────────────── */

function restorePrefs() {
  const prefs = loadPrefs();
  if (prefs.mode) {
    const radio = document.querySelector(`input[name="mode"][value="${prefs.mode}"]`);
    // Nunca abre já em "Executar": o modo real precisa ser escolhido a cada sessão.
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
  // Trocar o destino ou "versão mais nova" invalida o plano mostrado: confira de novo.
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
    filterWait = setTimeout(loadPreviewLists, 250);  // espera parar de digitar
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

/** Os cartões que dependem da configuração dizem o que falta, em vez de "Carregando…". */
function showNotConfigured() {
  const message = "Ainda não configurado. Preencha as pastas em Configurações.";
  for (const id of ["tri-summary", "cat-summary", "dats-summary", "orig-summary"]) $(`#${id}`).textContent = message;
  $("#env-list").replaceChildren(el("li", { class: "muted", text: message }));
  $("#pv-image").replaceChildren(el("option", { value: "", text: "Ainda não configurado" }));
  const badge = $("#env-badge");
  badge.className = "badge badge-warn";
  badge.textContent = "Falta configurar";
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
    await loadFavorites();  // antes dos steps: desenhar a lista apagaria o favorito atual
    [info] = await Promise.all([loadInfo(), loadSteps()]);
  } catch (e) {
    toast(`Falha ao carregar: ${e.message}`, true);
  }
  // Sem configuração: abre direto nas Configurações (EVS-WO-006).
  if (info && info.configured === false) openSettings(ESSENTIALS).catch((e) => toast(e.message, true));
  try {
    const snap = await api("/api/status");
    state.lastSeq = snap.last_seq;
    state.instance = snap.instance || "";
    if (snap.job) {
      applyJob(snap.job);
      state.logJob = snap.job.id;  // o começo do log dele saiu antes de esta página abrir
      showLogTrimmed();
    }
  } catch { /* servidor fora do ar: o SSE mostra o estado */ }
  connectEvents();
  syncCommandState();
  loadReports();
  // Sem configuração, ferramentas e prévia não têm o que mostrar (voltam ao gravar).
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
