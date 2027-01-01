/* ============================================================
   EmuPipeline Control Center — commands.js  (EVS-WO-007 T2/T4)
   Benchmark do upscale e catálogo de ROMs. Os comandos são os do terminal,
   rodados pelo servidor; a saída chega pelo evento "cmd".
   Usa $, el, api, toast, fmtSize, shortPath (app.js) e openPicker (settings.js).
   ============================================================ */
"use strict";

const cmdState = { kind: null, running: false, starting: false, finished: new Set() };

const CMD_TITLE = {
  "upscale-bench": "Benchmark do upscale",
  "catalog-scan": "Catálogo: varrer uma pasta",
  "catalog-import-dat": "Catálogo: importar DAT",
  "dats-fetch": "Baixar DATs da internet",
  "archive-pack": "Empacotar o que foi baixado",
};

let datsSources = [];

function field(label, input, help) {
  // O rótulo aponta para o campo (nome acessível; clicar no rótulo foca o campo).
  const target = input.matches("input, select, textarea") ? input : input.querySelector("input, select, textarea");
  return el("div", { class: "field" }, el("label", { text: label, for: target && target.id ? target.id : null }), input,
    help ? el("div", { class: "cfg-hint", text: help }) : null);
}

// Estado real no servidor (recarregou a página, ou o servidor reiniciou).
async function syncCommandState() {
  try {
    const data = await api("/api/commands");
    cmdState.running = data.running;
    refreshCommandButton();
  } catch { /* o SSE tenta de novo */ }
}

function openCommand(kind) {
  rememberOpener("cmd");
  // Um comando rodando: reabrir mostra ele (log e formulário como estão), mesmo que
  // o botão seja de outro comando; refazer o formulário apagaria a saída dele.
  if ((cmdState.running || cmdState.starting) && cmdState.kind) {
    $("#cmd-overlay").classList.remove("hidden");
    refreshCommandButton();
    $("#btn-cmd-close").focus();
    if (kind !== cmdState.kind) toast(`${CMD_TITLE[cmdState.kind]} ainda está rodando.`);
    return;
  }
  cmdState.kind = kind;
  $("#cmd-title").textContent = CMD_TITLE[kind];
  const form = $("#cmd-form");
  form.replaceChildren();
  if (kind === "upscale-bench") {
    form.append(
      el("p", { class: "hint", text: "Reduz algumas imagens da biblioteca, amplia de volta com cada modelo e compara com a original. Menor RMSE = mais fiel. Leva alguns minutos." }),
      field("Modelos (vazio: todos)", el("input", { id: "cmd-models", type: "text", class: "cfg-input mono", placeholder: "realesrgan-x4plus,realesrgan-x4plus-anime" }), "Separados por vírgula."),
      field("Tamanhos de bloco (tile)", el("input", { id: "cmd-tiles", type: "text", class: "cfg-input mono", value: "0" }), "0 é automático; menor usa menos memória de vídeo. Ex.: 0,128,256."),
      field("Imagens", el("input", { id: "cmd-images", type: "number", class: "cfg-input", min: 1, max: 50, value: 5 })),
      field("Escala", el("select", { id: "cmd-scale", class: "cfg-input" },
        el("option", { value: "", text: "a da configuração" }), ...[2, 3, 4].map((n) => el("option", { value: n, text: `${n}x` })))));
  } else if (kind === "catalog-scan") {
    const path = el("input", { id: "cmd-path", type: "text", class: "cfg-input mono", placeholder: "/run/media/…/Emulation/roms" });
    form.append(
      el("p", { class: "hint", text: "Só lê os ROMs; grava apenas no catálogo. Uma varredura nova pula os arquivos que não mudaram." }),
      field("Pasta de ROMs", el("div", { class: "cfg-path" }, path,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Escolher pasta", onclick: () => openPicker(["cmd"], path.value, (v) => { path.value = v; }) }, icon("folder")))),
      field("Dispositivo", el("input", { id: "cmd-device", type: "text", class: "cfg-input mono", placeholder: "steamdeck" }), "Nome livre: pc, steamdeck, hd-1…"),
      field("Sistema (se a pasta é de um só)", el("input", { id: "cmd-system", type: "text", class: "cfg-input mono", placeholder: "psx" })),
      field("Threads", el("input", { id: "cmd-threads", type: "number", class: "cfg-input", min: 1, max: 16, value: 1 }), "Use 4 ou mais em SSD."),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-full", type: "checkbox" }), " Hash completo também dos arquivos grandes (lento)"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-rescan", type: "checkbox" }), " Reler tudo, mesmo o que não mudou"),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-dry", type: "checkbox" }), " Só contar os arquivos (não lê o conteúdo)"));
  } else if (kind === "dats-fetch") {
    const source = el("select", { id: "cmd-source", class: "cfg-input" },
      ...datsSources.map((x) => el("option", { value: x.id, text: `${x.label} (${x.id})` })));
    form.append(
      el("p", { class: "hint", text: "Baixa o DAT, confere que é um DAT de verdade e guarda. A versão antiga nunca é apagada. No libretro, informe o nome do arquivo ou um trecho dele." }),
      field("Fonte", source),
      field("Nomes dos arquivos (um por linha; vazio: o padrão da fonte)", el("textarea", { id: "cmd-names", class: "cfg-input mono", rows: 3, placeholder: "Nintendo - Super Nintendo Entertainment System.dat" })),
      field("Ou todos os nomes que contêm…", el("input", { id: "cmd-match", type: "text", class: "cfg-input mono", placeholder: "Sony" }), "No máximo 25 arquivos."));
  } else if (kind === "archive-pack") {
    form.append(
      el("p", { class: "hint", text: "Reúne as ferramentas e os DATs baixados numa pasta, com MANIFEST.json (de onde veio cada arquivo), SHA256SUMS e um README, e confere tudo. Só empacota: nada é enviado para a internet. O pacote não dá licença de uso; cada arquivo mantém a dos autores." }),
      el("label", { class: "checkbox-label" }, el("input", { id: "cmd-dry", type: "checkbox", checked: true }), " Só mostrar o que entraria (não grava nada)"));
  } else {
    const dats = el("textarea", { id: "cmd-dats", class: "cfg-input mono", rows: 3, placeholder: "/home/deck/dats/Nintendo - SNES.dat" });
    form.append(
      el("p", { class: "hint", text: "Sem DAT, nada é identificado. Aceita No-Intro, Redump, MAME e FBNeo." }),
      field("Arquivos DAT (um caminho por linha)", el("div", { class: "cfg-path" }, dats,
        el("button", { type: "button", class: "btn-chip", "aria-label": "Escolher arquivo DAT", title: "Adiciona o arquivo escolhido",
          onclick: () => openPicker(["cmd"], "", (v) => { dats.value = (dats.value.trim() ? `${dats.value.trim()}\n` : "") + v; }, "file") }, icon("file")))));
  }
  cmdPending.length = 0;
  $("#cmd-log").textContent = "";
  $("#cmd-overlay").classList.remove("hidden");
  refreshCommandButton();
  $("#btn-cmd-close").focus();
}

function closeCommand() {
  $("#cmd-overlay").classList.add("hidden");
  restoreFocus("cmd");
}

function refreshCommandButton() {
  const busy = cmdState.running || cmdState.starting;
  $("#btn-cmd-run").disabled = busy;
  $("#btn-cmd-run").textContent = busy ? "Rodando…" : "Executar";
  $("#btn-cmd-cancel").classList.toggle("hidden", !cmdState.running);
  refreshRunButton();  // a execução de steps espera o comando terminar
}

async function cancelCommand() {
  $("#btn-cmd-cancel").disabled = true;
  try {
    const r = await api("/api/cancel", { method: "POST" });
    if (!r.cancelled) toast("Nada em andamento para cancelar.");
  } catch (e) { toast(e.message, true); }
  finally { $("#btn-cmd-cancel").disabled = false; }
}

// Saída do comando: no máximo CMD_LOG_MAX caracteres (uma varredura longa não
// cresce sem fim) e uma escrita por quadro de tela, não uma por linha.
const CMD_LOG_MAX = 200000;
const cmdPending = [];
let cmdFlush = 0;

function writeCmdLog(text) {
  cmdPending.push(text);
  if (cmdFlush) return;
  cmdFlush = requestAnimationFrame(() => {
    cmdFlush = 0;
    const log = $("#cmd-log");
    let all = log.textContent + cmdPending.splice(0).join("");
    if (all.length > CMD_LOG_MAX) all = "…\n" + all.slice(all.length - CMD_LOG_MAX);
    log.textContent = all;
    log.scrollTop = log.scrollHeight;
  });
}

function commandBody() {
  const v = (id) => $(`#${id}`).value.trim();
  if (cmdState.kind === "upscale-bench") {
    const list = (id) => v(id).split(",").map((x) => x.trim()).filter(Boolean);
    const body = { models: list("cmd-models"), tiles: list("cmd-tiles").map(Number), images: parseInt(v("cmd-images"), 10) };
    if (v("cmd-scale")) body.scale = parseInt(v("cmd-scale"), 10);
    return ["/api/bench", body];
  }
  if (cmdState.kind === "catalog-scan") {
    return ["/api/catalog/scan", {
      path: v("cmd-path"), device: v("cmd-device"), system: v("cmd-system") || null,
      threads: parseInt(v("cmd-threads"), 10) || null, full: $("#cmd-full").checked,
      rescan: $("#cmd-rescan").checked, dry_run: $("#cmd-dry").checked,
    }];
  }
  if (cmdState.kind === "dats-fetch") {
    return ["/api/dats/fetch", {
      source: v("cmd-source"), match: v("cmd-match") || null,
      names: v("cmd-names").split("\n").map((x) => x.trim()).filter(Boolean),
    }];
  }
  if (cmdState.kind === "archive-pack") return ["/api/archive/pack", { dry_run: $("#cmd-dry").checked }];
  return ["/api/catalog/import-dat", { files: v("cmd-dats").split("\n").map((x) => x.trim()).filter(Boolean) }];
}

async function runCommand() {
  if (cmdState.running || cmdState.starting) return;  // clique duplo: um comando só
  const [url, body] = commandBody();
  cmdState.starting = true;
  refreshCommandButton();
  cmdPending.length = 0;
  $("#cmd-log").textContent = "";
  try {
    const r = await api(url, { method: "POST", body });
    // O SSE pode ter trazido o fim do comando antes desta resposta.
    cmdState.running = !cmdState.finished.has(r.job.id);
  } catch (e) { toast(e.message, true); }
  finally {
    cmdState.starting = false;
    refreshCommandButton();
  }
}

function applyCmdEvent(ev) {
  writeCmdLog(`${ev.line}\n`);
}

function applyCmdJob(job) {
  cmdState.running = job.status === "running";
  if (!cmdState.running) cmdState.finished.add(job.id);
  refreshCommandButton();
  if (job.status === "running") return;
  const ok = job.status === "done";
  writeCmdLog(ok ? "\n✓ Concluído.\n"
    : job.status === "cancelled" ? "\n■ Cancelado.\n"
    : `\n✗ Terminou com erro (código ${job.returncode}).\n`);
  if (ok) { loadCatalog(); loadDats(); }
}

/* ── resumo do catálogo ─────────────────────────────────────────── */

async function loadCatalog() {
  let data;
  try { data = await api("/api/catalog"); } catch (e) { $("#cat-summary").textContent = e.message; return; }
  const summary = $("#cat-summary");
  if (!data.exists) { summary.textContent = "Ainda não existe. Importe um DAT e varra uma pasta."; $("#cat-table").replaceChildren(); return; }
  const units = data.systems.reduce((n, s) => n + s.units, 0);
  const known = data.systems.reduce((n, s) => n + s.identified, 0);
  summary.textContent = `${data.volumes.length} volume(s) · ${data.dats.length} DAT(s) · ${units ? Math.round(100 * known / units) : 0}% identificado`;
  const partial = data.volumes.filter((v) => v.last_status !== "done").map((v) => v.device);
  if (partial.length) summary.textContent += ` · ⚠ a última varredura não terminou: ${partial.join(", ")}`;
  const rows = data.systems.map((s) => el("tr", {},
    el("td", { text: s.device }), el("td", { text: s.system }),
    el("td", { class: "num", text: s.files }), el("td", { class: "num", text: fmtSize(s.bytes) }),
    el("td", { class: "num", text: s.units ? `${Math.round(100 * s.identified / s.units)}%` : "—" }),
    el("td", { class: "num", text: s.quick_only || "" }),
    el("td", { class: "num", text: s.errors || "" })));
  $("#cat-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Dispositivo", "Sistema", "Arquivos", "Tamanho", "Identif.", "Só rápido", "Erros"].map((h) => el("th", { text: h, title: h === "Só rápido" ? "Arquivos grandes lidos só no início e no fim: não casam com DAT" : null })))),
    el("tbody", {}, ...rows));
}

/* ── DATs baixados ──────────────────────────────────────────────── */

async function loadDats() {
  let data;
  try { data = await api("/api/dats"); } catch (e) { $("#dats-summary").textContent = e.message; return; }
  datsSources = data.sources;
  const bad = data.downloaded.filter((d) => d.state !== "ok").length;
  $("#dats-summary").textContent = data.downloaded.length
    ? `${data.downloaded.length} DAT(s) em ${shortPath(data.root)}${bad ? ` · ${bad} com problema` : ""}${data.downloaded.filter((d) => d.detail).map((d) => ` · ${d.detail}`).join("")}`
    : `Nenhum DAT baixado. Pasta: ${shortPath(data.root)}`;
  const rows = data.downloaded.map((d) => el("tr", {},
    el("td", { text: d.source }), el("td", { text: d.name }), el("td", { text: d.dat_version }),
    el("td", { class: "num", text: d.games }), el("td", { text: d.fetched_at.slice(0, 10) }),
    el("td", { text: d.state === "ok" ? "ok" : `⚠ ${d.state}`, title: d.detail || "" })));
  $("#dats-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Fonte", "Arquivo", "Versão", "Jogos", "Baixado", "Estado"].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows));
}

function bindCommands() {
  $("#btn-dats-fetch").addEventListener("click", () => openCommand("dats-fetch"));
  $("#btn-dats-pack").addEventListener("click", () => openCommand("archive-pack"));
  $("#btn-dats-refresh").addEventListener("click", loadDats);
  $("#btn-bench-open").addEventListener("click", () => openCommand("upscale-bench"));
  $("#btn-cat-scan").addEventListener("click", () => openCommand("catalog-scan"));
  $("#btn-cat-dat").addEventListener("click", () => openCommand("catalog-import-dat"));
  $("#btn-cat-refresh").addEventListener("click", loadCatalog);
  $("#btn-cmd-close").addEventListener("click", closeCommand);
  $("#btn-cmd-run").addEventListener("click", runCommand);
  $("#btn-cmd-cancel").addEventListener("click", cancelCommand);
}
